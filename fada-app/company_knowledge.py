"""Fada knowledge with private, company and project visibility."""
import re
import secrets

from access_policy import is_owner
from company_workspace import configured_tenant_id
from native_gateway import identity
from workspace import manages


def projects(c,person):
    assigned={row[0] for row in c.execute('SELECT DISTINCT project_id FROM jobs WHERE assignee=?',(person['email'],))}
    return [dict(row) for row in c.execute('SELECT id,name,native_team_id FROM projects ORDER BY name')
            if row['id'] in assigned or manages(c,person,row['id'])]


def tenant_actor(person):
    tenant=configured_tenant_id()
    if not tenant or not person:
        raise PermissionError()
    return tenant,identity(person['email'])


def collection(c,person,kind,*,item='',search=''):
    tenant,owner=tenant_actor(person)
    visible=projects(c,person) if kind=='vault' else []
    args=[tenant,kind,owner]
    sql="""SELECT id,title,content,owner,scope,project_id,updated FROM company_knowledge
           WHERE tenant_id=? AND kind=? AND ((scope='private' AND owner=?)"""
    if kind=='vault':
        sql+=" OR scope='company'"
        if visible:
            sql+=" OR (scope='project' AND project_id IN ("+','.join('?' for _ in visible)+"))"
            args.extend(p['id'] for p in visible)
    sql+=')'
    if item:
        sql+=' AND id=?'
        args.append(item)
    if search:
        sql+=' AND (instr(lower(title),lower(?))>0 OR instr(lower(content),lower(?))>0)'
        args.extend((search,search))
    rows=[]
    for row in c.execute(sql+' ORDER BY updated DESC,id LIMIT 100',args):
        editable=(row['owner']==owner if row['scope']=='private' else is_owner(person)
                  if row['scope']=='company' else manages(c,person,row['project_id']))
        rows.append(dict(id=row['id'],title=row['title'],scope=row['scope'],project_id=row['project_id'],
                         updated=row['updated'],editable=editable,
                         content=row['content'] if item else row['content'][:240]))
    if item and not rows:
        raise LookupError()
    return {'items':rows,'projects':[p for p in visible if manages(c,person,p['id'])],
            'company':kind=='vault' and is_owner(person)}


def save(c,person,kind,item,title,content,scope,project):
    tenant,owner=tenant_actor(person)
    if not (0<len(title)<=140 and len(content)<=16000 and content and
            kind in ('memory','vault') and scope in ('private','company','project')):
        raise ValueError()
    if kind=='memory' and scope!='private' or scope=='company' and not is_owner(person):
        raise PermissionError()
    project_id=None
    if scope=='project':
        if not re.fullmatch(r'[0-9]{1,12}',project):
            raise ValueError()
        project_id=int(project)
        if not any(p['id']==project_id and manages(c,person,project_id) for p in projects(c,person)):
            raise PermissionError()
    if item:
        existing=collection(c,person,kind,item=item)['items'][0]
        if not existing['editable'] or (scope,project_id)!=(existing['scope'],existing['project_id']):
            raise PermissionError()
        c.execute('''UPDATE company_knowledge SET title=?,content=?,updated=unixepoch()
                     WHERE tenant_id=? AND id=? AND kind=?''',(title,content,tenant,item,kind))
    else:
        item=secrets.token_hex(16)
        c.execute('INSERT INTO company_knowledge VALUES (?,?,?,?,?,?,?,?,unixepoch())',
                  (tenant,item,owner,kind,scope,project_id,title,content))
    c.commit()
    return item


def private_memory(c,person):
    tenant,owner=tenant_actor(person)
    return [dict(row) for row in c.execute('''SELECT title,substr(content,1,600) AS content FROM company_knowledge
              WHERE tenant_id=? AND owner=? AND kind='memory' AND scope='private' ORDER BY updated DESC LIMIT 5''',
                                          (tenant,owner))]
