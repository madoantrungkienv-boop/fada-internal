import re

from access_policy import is_manager,is_owner
import task_pipeline as pipeline
import company_chat
import company_knowledge
import goclaw_work
from company_workspace import configured_tenant_id
from fada_views import date_label, display_names, due_state
from facebook_publish import media_kind
from integrations import load_settings, settings_path
from native_gateway import identity
from staff_board import TENANT,project_uid
from workspace import ACTIVE, can_read, manages

STATES=('Đã giao','Đang làm','Bị chặn','Cần sửa','Chờ duyệt','Đã duyệt','Hoàn thành')


def choices(c,email,kind,job):
    return [dict(id=row['id'],name=row['name'],shared=bool(row['shared']))
            for row in pipeline.available_resources(c,email,kind,job)]


def legacy_location(path):
    if match:=re.fullmatch(r'/job/([a-f0-9]{32})',path):
        return '/work/tasks/'+match[1]
    if re.fullmatch(r'/ai/(agents|skills)(/[a-f0-9]{32})?',path):
        return path[3:]
    return {'/jobs/board':'/work','/jobs/projects':'/work/projects','/team':'/work/members',
            '/report':'/work/report','/integrations':'/channels?view=company','/account':'/work/account',
            '/ai':'/work/ai','/ai/channel':'/channels'}.get(path)


def data(c,person,route,query,root,authorize=None):
    email=person['email']
    lead=is_manager(person)
    owner=is_owner(person)
    if route=='session':
        return dict(email=email,lead=lead,owner=owner,role=person['role'],displayName=display_names(c).get(email,email),
                    gatewayUser=identity(email),gatewayTenant=configured_tenant_id() or TENANT,
                    companyWorkspace=configured_tenant_id() is not None,nativeWork=goclaw_work.enabled())
    if route in ('work/agents','work/skills') and authorize:
        task_id=query.get('task',[''])[0]
        task=pipeline.context(c,person,task_id,query.get('mode',['work'])[0]) if task_id else None
        if task_id and not task:
            raise LookupError()
        return goclaw_work.catalogue(c,root,person,authorize,route.split('/')[1],agent=query.get('agent',[''])[0],
                                     resource=query.get('resource',[''])[0],task=task)
    if route=='chat' or re.fullmatch(r'chat/[a-f0-9]{32}',route):
        return company_chat.load(c,person,route.partition('/')[2],root=root,authorize=authorize)
    if re.fullmatch(r'(memory|vault)(/[a-f0-9]{32})?',route):
        kind,_,item=route.partition('/')
        return company_knowledge.collection(c,person,kind,item=item,search=query.get('q',[''])[0][:100])
    if route=='teams' or re.fullmatch(r'teams/[a-f0-9-]{36}',route):
        company_knowledge.tenant_actor(person)
        team=route.partition('/')[2]
        projects=company_knowledge.projects(c,person)
        if team:
            selected=next((p for p in projects if team in (project_uid(p),p['native_team_id'])),None)
            if selected is None:
                raise LookupError()
            tasks=[dict(id=row['id'],title=row['title'],status=row['status'],due=date_label(row['due']))
                   for row in c.execute('SELECT * FROM jobs WHERE project_id=? ORDER BY due,id',(selected['id'],))
                   if can_read(c,person,row)]
            return {'project':selected['name'],'tasks':tasks}
        return {'projects':[dict(id=project_uid(p),name=p['name']) for p in projects]}
    if route=='board':
        names=display_names(c)
        projects=[dict(row) for row in c.execute('SELECT * FROM projects ORDER BY name') if manages(c,person,row['id'])]
        managed_projects={project['id'] for project in projects}
        tasks=[dict(row) for row in c.execute('SELECT * FROM jobs ORDER BY due,id') if can_read(c,person,row)]
        name_by_id=dict(c.execute('SELECT id,name FROM projects'))
        safe=[]
        for row in tasks:
            safe.append(dict(id=row['id'],title=row['title'],status=row['status'],due=date_label(row['due']),
                         timing=due_state(row),assignee=row['assignee'],owner=names.get(row['assignee'],row['assignee']),
                         project=name_by_id.get(row['project_id'],'Dự án'),projectId=row['project_id'],
                         managed=row['project_id'] in managed_projects,publish=bool(row['requires_publish'])))
        people=[dict(email=x['email'],name=names.get(x['email'],x['email'])) for x in c.execute(
                "SELECT email FROM people WHERE role='member' AND email NOT IN (SELECT email FROM locked_people) ORDER BY email")] if projects else []
        return dict(tasks=safe,states=STATES,projects=[dict(id=p['id'],name=p['name']) for p in projects],people=people)
    if route.startswith('job/'):
        job=c.execute('SELECT * FROM jobs WHERE id=?',(route.split('/')[1],)).fetchone()
        if not can_read(c,person,job):
            raise LookupError()
        managed=manages(c,person,job['project_id'])
        assigned=job['assignee']==email
        editable=job['status'] in ACTIVE
        project=c.execute('SELECT name FROM projects WHERE id=?',(job['project_id'],)).fetchone()
        files=[]
        for row in c.execute('SELECT id,name,substr(data,1,16) AS prefix FROM attachments WHERE job_id=? ORDER BY rowid',(job['id'],)):
            try:
                media_kind(row['prefix'])
                media=True
            except ValueError:
                media=False
            files.append(dict(id=row['id'],name=row['name'],media=media))
        reviews=[dict(row) for row in c.execute("""SELECT actor,event,note,created FROM job_history WHERE job_id=?
                  AND event IN ('Nhận xét','Đã duyệt','Cần sửa') AND note<>'' ORDER BY id DESC LIMIT 40""",(job['id'],))]
        approval=pipeline.approval(c,job)
        receipt=c.execute('SELECT status,permalink FROM facebook_receipts WHERE job_id=? AND revision=?',(job['id'],job['revision'])).fetchone()
        draft=pipeline.editable_draft(c,job,email) if assigned and editable else ''
        mode='work' if assigned and editable else 'review' if managed and job['status']=='Chờ duyệt' else 'publish' if assigned and approval and job['status']=='Đã duyệt' else None
        ai=pipeline.latest(c,job,mode,email) if mode else None
        tools=None
        if mode=='work' or (mode in ('review','publish') and goclaw_work.enabled()):
            connection=c.execute('SELECT provider FROM ai_connections WHERE email=?',(email,)).fetchone()
            native=goclaw_work.enabled()
            tools=dict(agents=[] if native else choices(c,email,'agent',job),
                       skills=[] if native else choices(c,email,'skill',job),
                       connected=connection is not None,native=native)
        channel=pipeline.personal_channel(c,root,job['assignee']) if assigned or managed else None
        return dict(id=job['id'],title=job['title'],brief=job['brief'],status=job['status'],due=date_label(job['due']),dueValue=job['due'],
                    timing=due_state(job),assignee=job['assignee'],project=project['name'] if project else 'Dự án',
                    revision=job['revision'],assignmentVersion=job['assignment_version'],result=job['draft'],draft=draft,
                    assigned=assigned,managed=managed,editable=editable,files=files,reviews=reviews,mode=mode,
                    tools=tools,ai=ai['output'] if ai else None,
                    requiresPublish=bool(job['requires_publish']),approval=dict(approval) if approval else None,
                    channel=channel,receipt=dict(receipt) if receipt else None)
    if (route in ('projects','report') and not lead) or (route in ('team','integrations','access-audit') and not owner):
        raise PermissionError()
    if route=='projects':
        projects=[dict(row) for row in c.execute('SELECT * FROM projects ORDER BY name') if manages(c,person,row['id'])]
        members=[dict(row) for row in c.execute("SELECT email FROM people WHERE role IN ('lead','member') AND email NOT IN (SELECT email FROM locked_people) ORDER BY email")] if owner else []
        grants=[dict(row) for row in c.execute('SELECT * FROM project_managers')] if owner else []
        resources={kind:[dict(id=row['id'],name=row['name']) for row in pipeline.available_resources(c,email,kind)]
                   for kind in ('agent','skill')}
        if goclaw_work.enabled() and authorize:
            resources={kind:[item for item in goclaw_work.catalogue(c,root,person,authorize,kind+'s')['items'] if item.get('owned')]
                       for kind in ('agent','skill')}
        shares=[dict(row) for row in c.execute("""SELECT g.*,coalesce(a.name,s.name) AS name
              FROM project_ai_grants g LEFT JOIN personal_agents a ON g.kind='agent' AND a.id=g.item_id
              LEFT JOIN personal_skills s ON g.kind='skill' AND s.id=g.item_id""")
                if manages(c,person,row['project_id']) and (owner or row['owner_email']==email)]
        resource_names={item['id']:item['name'] for entries in resources.values() for item in entries}
        for share in shares:
            share['name']=share['name'] or resource_names.get(share['item_id']) or share['item_id']
        return dict(projects=projects,members=members,grants=grants,resources=resources,shares=shares)
    if route=='report':
        names=display_names(c)
        jobs=[job for job in c.execute('SELECT * FROM jobs') if manages(c,person,job['project_id'])]
        pending=[dict(id=job['id'],title=job['title'],revision=job['revision'],assignee=names.get(job['assignee'],job['assignee']))
                 for job in sorted(jobs,key=lambda row:(row['due'],row['id'])) if job['status']=='Chờ duyệt']
        result=[]
        for row in c.execute("SELECT email FROM people WHERE role='member' ORDER BY email"):
            member=row['email']
            assigned=[j for j in jobs if j['assignee']==member]
            if not assigned and not owner:
                continue
            result.append(dict(email=member,name=names.get(member,member),total=len(assigned),
                review=sum(j['status']=='Chờ duyệt' for j in assigned),done=sum(j['status']=='Hoàn thành' for j in assigned),
                approved=sum(j['status']=='Đã duyệt' for j in assigned),overdue=sum(due_state(j)=='overdue' for j in assigned)))
        posts=[dict(id=row['id'],title=row['title'],permalink=row['permalink']) for row in c.execute("""SELECT j.id,j.title,j.project_id,f.permalink FROM facebook_receipts f JOIN jobs j
                ON j.id=f.job_id AND j.revision=f.revision WHERE f.status='published' AND f.permalink IS NOT NULL""")]
        allowed_ids={j['id'] for j in jobs}
        posts=[post for post in posts if post['id'] in allowed_ids]
        return dict(members=result,posts=posts,pending=pending)
    if route=='team':
        return {'members':[dict(r) for r in c.execute("""SELECT email,role,email IN(SELECT email FROM locked_people) AS locked
                     FROM people ORDER BY role,email""")]}
    if route=='access-audit':
        return {'records':[dict(row) for row in c.execute('SELECT * FROM access_audit ORDER BY id DESC LIMIT 200')]}
    if route=='integrations':
        from native_reminders import pending_receipts
        telegram=c.execute('SELECT channel,chat FROM native_reminder_target WHERE id=1').fetchone()
        facebook=load_settings(root,'facebook') if settings_path(root,'facebook').is_file() else {}
        return dict(telegram=dict(telegram) if telegram else {},reminders=pending_receipts(c),
                    facebook={k:facebook[k] for k in ('page_id','label','version') if k in facebook})
    if route=='account':
        return dict(name=display_names(c).get(email,''),email=email,
                    hasPassword=bool(c.execute('SELECT 1 FROM account_passwords WHERE email=?',(email,)).fetchone()))
    if route=='channel':
        return pipeline.personal_channel(c,root,email) or {}
    if route=='connection':
        row=c.execute('SELECT model,notes,provider,display_name FROM ai_connections WHERE email=?',(email,)).fetchone()
        status=dict(row) if row else {}
        status['cleanupPending']=bool(c.execute(
            '''SELECT 1 FROM personal_ai_resources WHERE email=? AND retired=1
               UNION ALL SELECT 1 FROM company_provider_revocations WHERE email=? LIMIT 1''',(email,email)).fetchone())
        return status
    if route in ('agents','skills') or re.fullmatch(r'(agents|skills)/[a-f0-9]{32}',route):
        category,_,item_id=route.partition('/')
        task_id=query.get('task',[''])[0]
        mode=query.get('mode',['work'])[0]
        task=pipeline.context(c,person,task_id,mode) if task_id else None
        if task_id and not task:
            raise LookupError()
        kind='agent' if category=='agents' else 'skill'
        items=[dict(id=row['id'],name=row['name'],shared=bool(row['shared']),
                    instructions='' if row['shared'] else row['instructions'])
               for row in pipeline.available_resources(c,email,kind,task)]
        if item_id and not any(item['id']==item_id for item in items):
            raise LookupError()
        output=None
        if item_id and category=='agents':
            if task:
                result=pipeline.latest(c,task,mode,email,item_id)
                output=result['output'] if result else None
            else:
                output=c.execute('SELECT last_output FROM personal_agents WHERE id=? AND email=?',(item_id,email)).fetchone()['last_output']
        return dict(items=items,skills=[dict(id=row['id'],name=row['name'],shared=bool(row['shared']))
                    for row in pipeline.available_resources(c,email,'skill',task)],output=output,
                    task=dict(id=task['id'],title=task['title'],brief=task['brief'],mode=mode) if task else None)
    raise LookupError()
