"""Exercise scope and migration on the isolated company Gateway, without model usage."""
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.error import HTTPError
import json
import os
import sys
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from cryptography.fernet import Fernet
import portal
import company_chat
import company_knowledge as knowledge
from company_workspace import PERSONAL,company_lease,enroll,revoke_generation
from native_gateway import access,http,identity
from personal_agents import create
from personal_tenants import TenantDirectory
from install_manager import install

stage=Path(sys.argv[1]).resolve()
assert stage.parent==Path('/opt/fada') and stage.name.startswith('native-staging.')
port=int(os.environ['FADA_GOCLAW_PORT'])
assert port==14645


def denied(call,status):
    try:
        call()
    except HTTPError as error:
        assert error.code==status
    else:
        raise AssertionError('Expected HTTP denial')


with TemporaryDirectory() as path:
    root=Path(path)
    portal.ROOT=root
    (root/'.env').write_text('FADA_GATEWAY_TOKEN='+access(stage)+'\n')
    (root/'ai-encryption.key').write_bytes(Fernet.generate_key())
    owner,lead,member,peer=('owner@company.test','lead@company.test','member@company.test','peer@company.test')
    (root/'bootstrap-roles.json').write_text(json.dumps({'owners':[owner],'lead':lead,'admins':[member,peer]}))
    portal.initialize()
    directory=TenantDirectory(root,port)
    tenant=directory.get_or_create('fada')['id']
    os.environ['FADA_COMPANY_TENANT_ID']=tenant
    with closing(portal.db()) as c:
        for actor in (owner,lead,member,peer):
            enroll(c,directory,actor,tenant)

        def who(actor):
            return lambda db: db.execute('SELECT * FROM people WHERE email=? AND email NOT IN (SELECT email FROM locked_people)',
                                          (actor,)).fetchone()

        with company_lease(c,root,port,member,authorize=who(member)) as (_,call):
            fixture={'display_name':'Same label','kind':'openai','credential':'synthetic-fixture-not-a-key','generation':1}
            a=call(PERSONAL,fixture,method='PUT')
            assert call(PERSONAL)['id']==a['id'] and 'credential' not in a
            with company_lease(c,root,port,peer,authorize=who(peer)) as (_,other):
                denied(lambda:other(PERSONAL),409)
                b=other(PERSONAL,fixture,method='PUT')
                assert a['id']!=b['id'] and a['display_name']==b['display_name']
                denied(lambda:other(PERSONAL+'/run',{'provider_id':a['id'],'generation':1,'model':'gpt-4.1-mini',
                     'messages':[{'role':'user','content':'must stop before inference'}]}),409)
            listed=http(port,access(root),'/v1/providers',tenant=tenant)['providers'] or []
            assert all(p['id'] not in (a['id'],b['id']) for p in listed)
            assert revoke_generation(root,port,tenant,member,1)
            denied(lambda:call(PERSONAL),409)
            denied(lambda:call(PERSONAL,fixture,method='PUT'),409)
        print('PASS migration 101, same display name, credential ownership, company registry guard and generation fencing')

        agent=create(c,member,'Chat agent','Follow the test brief.')
        with c:
            c.execute('INSERT INTO company_chats VALUES (?,?,?,?,?,1,unixepoch())',
                      (tenant,identity(member),'a'*32,'Private chat',agent))
            c.execute('INSERT INTO company_chat_turns VALUES (?,?,?,?,?,?)',
                      (tenant,identity(member),'a'*32,1,'private input','private output'))
        assert company_chat.load(c,who(member)(c),'a'*32)['turns'][0]['answer']=='private output'
        for actor in (owner,lead,peer):
            try:
                company_chat.load(c,who(actor)(c),'a'*32)
            except LookupError:
                pass
            else:
                raise AssertionError('Private chat escaped owner scope')
        assert portal.native_api.data(c,who(peer)(c),'session',{},root)['gatewayTenant']==tenant
        assert portal.staff_board.rpc(c,who(peer)(c),'connect',{'tenant_id':'master'},root)['user_id']==identity(peer)
        assert portal.staff_board.rpc(c,who(member)(c),'fada.chat.get',{'id':'a'*32},root)['turns']
        try:
            portal.staff_board.rpc(c,who(peer)(c),'fada.chat.get',{'id':'a'*32},root)
        except portal.staff_board.Denied:
            pass
        else:
            raise AssertionError('WebSocket chat escaped owner scope')
        with c:
            c.execute("INSERT INTO ai_connections (email,credential,model,notes,provider) VALUES (?,?,?,'','openai')",
                      (member,b'fixture','fixture-model'))
        usage=('fada-simulated-run',member,tenant,a['id'],'fixture-model',1,2,None)
        with patch('company_chat.run',return_value=('fixture reply',None,usage)):
            reply=company_chat.send(c,root,who(member)(c),'a'*32,'','hello',authorize=who(member))
        assert reply['id']=='a'*32 and company_chat.load(c,who(member)(c),'a'*32)['turns'][-1]['answer']=='fixture reply'
        print('PASS Portal HTTP/WS actor metadata and private chat history scope')
        with c:
            c.execute('INSERT INTO project_managers VALUES (?,?)',(1,lead))
            c.execute('''INSERT INTO jobs(id,title,brief,assignee,due,status,project_id)
                         VALUES (?,'Scoped task','Brief',?,'2030-01-01T09:00','Đã giao',1)''',('b'*32,member))
        private=knowledge.save(c,who(member)(c),'memory',None,'Private note','Member only','private','')
        shared=knowledge.save(c,who(lead)(c),'vault',None,'Project note','Project only','project','1')
        common=knowledge.save(c,who(owner)(c),'vault',None,'Fada note','Everyone','company','')
        assert knowledge.collection(c,who(member)(c),'memory',item=private)['items'][0]['content']=='Member only'
        assert knowledge.collection(c,who(member)(c),'vault',item=shared)['items'][0]['content']=='Project only'
        assert knowledge.collection(c,who(peer)(c),'vault',item=common)['items'][0]['content']=='Everyone'
        for actor,kind,item in ((owner,'memory',private),(peer,'memory',private),(peer,'vault',shared)):
            try:
                knowledge.collection(c,who(actor)(c),kind,item=item)
            except LookupError:
                pass
            else:
                raise AssertionError('Knowledge escaped configured scope')
        try:
            knowledge.save(c,who(member)(c),'vault',shared,'Modified','Unauthorized','project','1')
        except PermissionError:
            pass
        else:
            raise AssertionError('Member edited managed project knowledge')
        team=portal.staff_board.project_uid({'id':1})
        assert len(portal.native_api.data(c,who(member)(c),'teams/'+team,{},root)['tasks'])==1
        try:
            portal.native_api.data(c,who(peer)(c),'teams/'+team,{},root)
        except LookupError:
            pass
        else:
            raise AssertionError('Team tasks escaped project scope')
        install(root,port,tenant)
        print('PASS private Memory, company/project Vault, Teams visibility, company reminder agent and skill')
