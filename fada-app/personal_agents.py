import secrets
from goclaw_bridge import run
from personal_ai import cipher
import task_pipeline as pipeline


def create(c, email, name, instructions):
    c.execute('BEGIN IMMEDIATE')
    count=c.execute('SELECT count(*) FROM personal_agents WHERE email=?',(email,)).fetchone()[0]
    if count>=32:
        raise ValueError('Agent limit reached')
    agent=secrets.token_hex(16)
    c.execute('INSERT INTO personal_agents(id,email,name,instructions,updated) VALUES (?,?,?,?,unixepoch())',
              (agent,email,name,instructions))
    c.commit()
    return agent


def find(c, email, agent_id):
    return c.execute('SELECT * FROM personal_agents WHERE id=? AND email=?',(agent_id,email)).fetchone()


def execute(c,root,email,agent,request,*,job=None,mode="work",skill=None,context=None):
    connection=c.execute('SELECT * FROM ai_connections WHERE email=?',(email,)).fetchone()
    if not connection:
        return None
    key=cipher(root).decrypt(connection['credential']).decode()
    instructions=agent['instructions']
    own_skill=skill
    if skill and skill['email']!=email:
        instructions += '\n\nHướng dẫn áp dụng cho công việc này:\n'+skill['instructions']
        own_skill=None
    output,tokens=run(root,email,key,connection['model'],'own-'+agent['id'][:26],context or {'request':request},connection['notes'],
                 connection_provider=connection['provider'],personal_agent=(agent['name'],instructions),
                 personal_skill=(own_skill['id'],own_skill['instructions']) if own_skill else None)
    c.execute('BEGIN IMMEDIATE')
    person=c.execute("""SELECT * FROM people WHERE email=?
                        AND email NOT IN (SELECT email FROM locked_people)""",(email,)).fetchone()
    current_connection=c.execute('SELECT * FROM ai_connections WHERE email=?',(email,)).fetchone()
    if not person or not current_connection or tuple(current_connection)!=tuple(connection):
        raise pipeline.StaleRun()
    if job:
        current=pipeline.context(c,person,job['id'],mode)
        if not current or any(current[field]!=job[field] for field in ('revision','assignment_version','assignee')):
            raise pipeline.StaleRun()
        if not pipeline.available_resource(c,email,'agent',agent['id'],current) or (
                skill and not pipeline.available_resource(c,email,'skill',skill['id'],current)):
            raise pipeline.StaleRun()
        run_key=(job['id'],job['revision'],mode,email,agent['id'])
        c.execute('INSERT OR REPLACE INTO task_ai_results VALUES (?,?,?,?,?,?,?,?,unixepoch())',
                  (*run_key,skill['id'] if skill else None,output,tokens))
        c.execute('INSERT OR REPLACE INTO task_ai_assignment_versions VALUES (?,?,?,?,?,?)',
                  (*run_key,job['assignment_version']))
    else:
        c.execute('UPDATE personal_agents SET last_output=?,updated=unixepoch() WHERE id=? AND email=?',
                  (output,agent['id'],email))
    c.commit()
    return output
