"""Connect the Fada task lifecycle to native GoClaw resources and runs."""

import json
import os
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode
from uuid import UUID

import company_inference
from ai_lifecycle import check_connection, gateway_port
from company_workspace import PERSONAL, company_lease, configured_tenant_id
from native_gateway import identity
import task_pipeline as pipeline
from workspace import record


def enabled():
    return os.environ.get('FADA_NATIVE_WORK') == '1' and bool(configured_tenant_id())


def shares(c, project, kind):
    return {row['item_id']:identity(row['owner_email']) for row in c.execute('''
        SELECT g.item_id,g.owner_email FROM project_ai_grants g JOIN people p ON p.email=g.owner_email
        WHERE g.project_id=? AND g.kind=? AND p.email NOT IN (SELECT email FROM locked_people)
        AND (p.role='owner' OR (p.role='lead' AND EXISTS (
            SELECT 1 FROM project_managers m WHERE m.project_id=g.project_id AND m.email=p.email)))
    ''',(project,kind))}


def catalogue(c, root, actor, authorize, category, *, agent='', resource='', fields=None, task=None):
    if category not in ('agents', 'skills') or not enabled():
        raise LookupError()
    route = PERSONAL+'/work/'+category
    if resource:
        route += '?'+urlencode({'resource':resource})
    elif category == 'skills' and agent:
        owner=shares(c,task['project_id'],'agent').get(agent,'') if task else ''
        route += '?'+urlencode({'agent':str(UUID(agent)),'agent_owner':owner})
    with company_lease(c,root,gateway_port(),actor['email'],authorize=authorize) as (_,call):
        try:
            result=call(route,fields)
        except HTTPError as error:
            if resource and error.code in (403,404,409):
                raise LookupError() from None
            raise
        if task and not resource and not fields:
            kind='agent' if category=='agents' else 'skill'
            grants=shares(c,task['project_id'],kind)
            if grants:
                scoped=call(PERSONAL+'/work/project-catalogue',{
                    'kind':kind,'shares':[{'id':item,'owner':owner} for item,owner in grants.items()]})
                items={item['id']:item for item in scoped['items']}
                items.update({item['id']:item for item in result['items']})
                result={'items':list(items.values())}
        return result


def run(c, root, actor, authorize, task_id, mode, agent_id, skill, request):
    email = actor['email']
    agent_id = str(UUID(agent_id))
    if mode not in pipeline.MODES or len(skill)>120 or len(request)>24000:
        raise ValueError('Invalid work request')
    task = pipeline.context(c,actor,task_id,mode)
    if not task:
        raise LookupError()
    connection = c.execute('SELECT * FROM ai_connections WHERE email=?',(email,)).fetchone()
    if not connection:
        raise company_inference.ModelUnavailable('Kết nối model của bạn để chạy Agent GoClaw.')

    def verify_task():
        current_actor = authorize(c)
        current = pipeline.context(c,current_actor,task_id,mode) if current_actor and current_actor['email']==email else None
        fields = ('revision','assignment_version','assignee','status')
        if not current or any(current[field]!=task[field] for field in fields):
            raise pipeline.StaleRun()
        if (agent_owner and shares(c,current['project_id'],'agent').get(agent_id)!=agent_owner or
                skill_owner and shares(c,current['project_id'],'skill').get(skill)!=skill_owner):
            raise pipeline.StaleRun()
        return current

    data = dict(title=task['title'],brief=task['brief'],request=request,stage=pipeline.MODES[mode])
    if mode in ('review','publish'):
        data['submitted_result'] = task['draft'][:12000]
        if mode=='publish':
            data['purpose']='Kiểm tra bản đã duyệt trước khi đăng. Không sửa hoặc đăng nội dung.'
    else:
        rows = c.execute('SELECT name,data FROM attachments WHERE job_id=? AND length(data)<=6000 ORDER BY rowid LIMIT 3',(task_id,))
        data['text_files'] = {row['name']:row['data'].decode('utf8',errors='replace') for row in rows
                              if Path(row['name']).suffix.lower() in ('.txt','.md','.csv')}
    message = json.dumps(data,ensure_ascii=False)
    if len(message.encode()) > 110000:
        raise ValueError('Tài liệu công việc quá dài cho lượt chạy này.')
    agent_owner=shares(c,task['project_id'],'agent').get(agent_id,'')
    skill_owner=shares(c,task['project_id'],'skill').get(skill,'')
    native = dict(task_id=str(UUID(task_id)),agent_id=agent_id,skill=skill,message=message,
                  agent_owner=agent_owner,skill_owner=skill_owner)
    output,tokens,usage = company_inference.run(c,root,email,connection,[],authorize=authorize,
                                               read_task=verify_task,native_task=native)
    c.execute('BEGIN IMMEDIATE')
    current=verify_task()
    check_connection(c,email,connection)
    c.execute('INSERT INTO personal_ai_usage VALUES (?,?,?,?,?,?,?,?)',usage)
    key=(task_id,current['revision'],mode,email,agent_id)
    c.execute('''INSERT INTO task_ai_results VALUES (?,?,?,?,?,?,?,?,unixepoch())
                 ON CONFLICT(job_id,revision,mode,email,agent_id) DO UPDATE SET
                 skill_id=excluded.skill_id,output=excluded.output,tokens=excluded.tokens,updated=excluded.updated''',
              (*key,skill or None,output,tokens))
    c.execute('''INSERT INTO task_ai_assignment_versions VALUES (?,?,?,?,?,?)
                 ON CONFLICT(job_id,revision,mode,email,agent_id) DO UPDATE SET assignment_version=excluded.assignment_version''',
              (*key,current['assignment_version']))
    if mode=='work' and not pipeline.editable_draft(c,current,email):
        pipeline.save_draft(c,current,email,output)
    record(c,task_id,email,'Chạy Agent GoClaw')
    c.commit()
    return output
