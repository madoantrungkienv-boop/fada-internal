import re
import secrets

from workspace import ACTIVE, can_read, manages
from access_policy import is_owner,is_manager
from personal_ai import cipher

MODES = {'work':'Thực hiện công việc','review':'Kiểm tra bản nộp','publish':'Chuẩn bị đăng bài'}

class StaleRun(Exception):
    pass


def context(c,person,job_id,mode):
    if mode not in MODES or not re.fullmatch(r'[a-f0-9]{32}',job_id):
        return None
    job=c.execute('SELECT * FROM jobs WHERE id=?',(job_id,)).fetchone()
    if not can_read(c,person,job):
        return None
    if mode=='review':
        return job if job['status']=='Chờ duyệt' and manages(c,person,job['project_id']) else None
    if job['assignee']!=person['email']:
        return None
    if mode=='publish':
        return job if job['status']=='Đã duyệt' and approval(c,job) else None
    return job if job['status'] in ACTIVE else None


def latest(c,job,mode,email,agent_id=None):
    sql="""SELECT r.* FROM task_ai_results r
           LEFT JOIN task_ai_assignment_versions v USING(job_id,revision,mode,email,agent_id)
           WHERE r.job_id=? AND r.revision=? AND r.mode=? AND r.email=? AND coalesce(v.assignment_version,0)=?"""
    args=[job['id'],job['revision'],mode,email,job['assignment_version']]
    if agent_id:
        sql+=' AND r.agent_id=?'
        args.append(agent_id)
    return c.execute(sql+' ORDER BY r.updated DESC,r.agent_id LIMIT 1',args).fetchone()


def editable_draft(c,job,email):
    draft=c.execute('SELECT content FROM task_drafts WHERE job_id=? AND email=? AND assignment_version=?',
                    (job['id'],email,job['assignment_version'])).fetchone()
    return draft['content'] if draft else job['draft'] if job['status']=='Cần sửa' else ''


def save_draft(c,job,email,content):
    c.execute('''INSERT INTO task_drafts(job_id,email,content,assignment_version)
                 VALUES (?,?,?,?) ON CONFLICT(job_id,email) DO UPDATE SET
                    content=excluded.content,assignment_version=excluded.assignment_version''',
              (job['id'],email,content,job['assignment_version']))


def approval(c,job):
    return c.execute('SELECT * FROM publication_approvals WHERE job_id=? AND revision=?',(job['id'],job['revision'])).fetchone()


def save_approval(c,job,page,asset,email):
    if not re.fullmatch(r'[0-9]{3,30}',page):
        raise ValueError('Page ID không hợp lệ.')
    if asset:
        from facebook_publish import media_kind
        file=c.execute('SELECT substr(data,1,16) FROM attachments WHERE id=? AND job_id=?',(asset,job['id'])).fetchone()
        if not file:
            raise ValueError('Tệp đăng không thuộc công việc.')
        media_kind(file[0])
    c.execute('INSERT INTO publication_approvals VALUES (?,?,?,?,?,unixepoch())',(job['id'],job['revision'],page,asset,email))


def personal_channel(c,root,email,*,with_token=False):
    row=c.execute('SELECT * FROM personal_publication_channels WHERE email=?',(email,)).fetchone()
    if not row:
        return None
    result={'label':row['label'],'page_id':row['page_id'],'version':row['version']}
    if with_token:
        result['token']=cipher(root).decrypt(row['credential']).decode()
    return result


def save_channel(c,root,email,config):
    credential=cipher(root).encrypt(config['token'].encode())
    c.execute('''INSERT INTO personal_publication_channels VALUES (?,?,?,?,?) ON CONFLICT(email) DO UPDATE SET
                 page_id=excluded.page_id,label=excluded.label,version=excluded.version,credential=excluded.credential''',
              (email,config['page_id'],config['label'],config['version'],credential))
    c.commit()


def create_skill(c,email,name,instructions):
    c.execute('BEGIN IMMEDIATE')
    count=c.execute('SELECT count(*) FROM personal_skills WHERE email=?',(email,)).fetchone()[0]
    if count>=32:
        raise ValueError('Đã đạt giới hạn 32 skill cá nhân.')
    skill_id=secrets.token_hex(16)
    c.execute('INSERT INTO personal_skills VALUES (?,?,?,?,unixepoch())',(skill_id,email,name,instructions))
    c.commit()
    return skill_id


def skill(c,email,skill_id):
    return c.execute('SELECT * FROM personal_skills WHERE email=? AND id=?',(email,skill_id)).fetchone()


def skill_options(c,email):
    return c.execute('SELECT id,name FROM personal_skills WHERE email=? ORDER BY name,id',(email,)).fetchall()


RESOURCE_TABLES = {'agent':'personal_agents','skill':'personal_skills'}


def available_resources(c,email,kind,task=None):
    table=RESOURCE_TABLES[kind]
    return c.execute(f"""SELECT resource.*,resource.email<>? AS shared
              FROM {table} resource
              WHERE resource.email=? OR EXISTS (
                  SELECT 1 FROM project_ai_grants grant_row JOIN people p ON p.email=grant_row.owner_email
                  WHERE grant_row.project_id=? AND grant_row.kind=? AND grant_row.item_id=resource.id
                  AND grant_row.owner_email=resource.email AND p.role IN ('lead','owner')
                  AND p.email NOT IN (SELECT email FROM locked_people)
              )
              ORDER BY shared,resource.name,resource.id""",(email,email,task['project_id'] if task else None,kind))


def available_resource(c,email,kind,item,task=None):
    return next((row for row in available_resources(c,email,kind,task) if row['id']==item),None)


def project_grant(c,person,project,kind,item,*,revoke=False):
    if not is_manager(person) or kind not in RESOURCE_TABLES:
        return False
    if not c.execute('SELECT 1 FROM projects WHERE id=?',(project,)).fetchone() or not manages(c,person,project):
        return False
    if revoke:
        c.execute('DELETE FROM project_ai_grants WHERE project_id=? AND kind=? AND item_id=? AND (owner_email=? OR ?)',
                  (project,kind,item,person['email'],is_owner(person)))
    elif available_resource(c,person['email'],kind,item):
        c.execute('INSERT INTO project_ai_grants VALUES (?,?,?,?) ON CONFLICT(project_id,kind,item_id) DO NOTHING',
                  (project,kind,item,person['email']))
    else:
        return False
    c.commit()
    return True
