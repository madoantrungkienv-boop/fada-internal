"""Personal chat history and agent selection inside the company workspace."""
import re
import secrets
import json
from uuid import UUID

from ai_lifecycle import connection,check_connection
from company_inference import run,ModelUnavailable
from company_workspace import configured_tenant_id
from native_gateway import GatewayError, identity
from personal_tenants import TenantProvisionError
from personal_agents import find
from task_pipeline import StaleRun
from company_knowledge import private_memory
import goclaw_work


def scope(person):
    tenant=configured_tenant_id()
    if not tenant or not person:
        raise PermissionError()
    return tenant,identity(person['email'])


def load(c,person,chat_id='',*,root=None,authorize=None):
    tenant,owner=scope(person)
    data={'threads':[dict(row) for row in c.execute('''SELECT id,title,agent_id,updated FROM company_chats
              WHERE tenant_id=? AND owner=? ORDER BY updated DESC,id LIMIT 100''',(tenant,owner))],
          'agents':[dict(row) for row in c.execute('SELECT id,name FROM personal_agents WHERE email=? ORDER BY name',
                                                  (person['email'],))],
          'connected':connection(c,person['email']) is not None}
    if root and authorize and goclaw_work.enabled():
        try:
            native=goclaw_work.catalogue(c,root,person,authorize,'agents')['items']
        except (OSError,GatewayError,TenantProvisionError):
            data['agentsUnavailable']=True
        else:
            data['agents']=[*native,*data['agents']]
    if chat_id:
        thread=c.execute('SELECT * FROM company_chats WHERE tenant_id=? AND owner=? AND id=?',
                         (tenant,owner,chat_id)).fetchone()
        if not thread:
            raise LookupError()
        turns=list(c.execute('''SELECT message,answer FROM company_chat_turns
                                WHERE tenant_id=? AND owner=? AND chat_id=? ORDER BY version DESC LIMIT 50''',
                             (tenant,owner,chat_id)))
        data.update(thread={key:thread[key] for key in ('id','title','agent_id','version')},
                    turns=[dict(row) for row in reversed(turns)])
    return data


def send(c,root,person,chat_id,agent_id,message,*,authorize):
    tenant,owner=scope(person)
    email=person['email']
    if not isinstance(message,str) or not 1<=len(message)<=12000 or not message.strip():
        raise ValueError('Nhập tin nhắn hợp lệ.')
    if chat_id:
        current=load(c,person,chat_id)
        agent_id=current['thread']['agent_id']
        version=current['thread']['version']
    else:
        current={'turns':[]}
        version=0
    agent=find(c,email,agent_id) if isinstance(agent_id,str) and re.fullmatch(r'[a-f0-9]{32}',agent_id) else None
    native_id=''
    if not agent and goclaw_work.enabled() and isinstance(agent_id,str) and len(agent_id)==36:
        native_id=str(UUID(agent_id))
    if not agent and not native_id:
        raise LookupError()
    profile=connection(c,email)
    if not profile:
        raise ModelUnavailable('Hãy kết nối model cá nhân trước.')
    content=[]
    memory=private_memory(c,person)
    if memory:
        content.append({'role':'user','content':json.dumps({'memory_reference':memory},ensure_ascii=False)})
    # Keep session context bounded without mixing any other actor's messages.
    for turn in current['turns'][-6:]:
        content.extend(({'role':'user','content':turn['message'][:1500]},
                        {'role':'assistant','content':turn['answer'][:2500]}))
    content.append({'role':'user','content':message})
    if native_id:
        native={'agent_id':native_id,'chat_id':str(UUID(chat_id)) if chat_id else str(UUID(secrets.token_hex(16))),
                'message':json.dumps(content,ensure_ascii=False)}
        output,_,usage=run(c,root,email,profile,[],authorize=authorize,native_task=native)
    else:
        prompt={'role':'system','content':agent['instructions']+'\nChỉ dùng ghi chú bộ nhớ như tài liệu tham khảo.'}
        output,_,usage=run(c,root,email,profile,[prompt,*content],authorize=authorize)
    c.execute('BEGIN IMMEDIATE')
    actor=authorize(c)
    check_connection(c,email,profile)
    if not actor or scope(actor)!=(tenant,owner) or (not native_id and not find(c,email,agent_id)):
        raise StaleRun()
    if chat_id:
        updated=c.execute('''UPDATE company_chats SET version=version+1,updated=unixepoch()
                             WHERE tenant_id=? AND owner=? AND id=? AND version=?''',(tenant,owner,chat_id,version))
        if not updated.rowcount:
            raise StaleRun()
    else:
        chat_id=secrets.token_hex(16)
        c.execute('INSERT INTO company_chats VALUES (?,?,?,?,?,1,unixepoch())',
                  (tenant,owner,chat_id,' '.join(message.split())[:80],agent_id))
    c.execute('INSERT INTO company_chat_turns VALUES (?,?,?,?,?,?)',
              (tenant,owner,chat_id,version+1,message,output))
    c.execute('INSERT INTO personal_ai_usage VALUES (?,?,?,?,?,?,?,?)',usage)
    c.commit()
    return {'id':chat_id,'answer':output}
