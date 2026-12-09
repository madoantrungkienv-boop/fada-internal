"""Exercise the shared task database through Teams, an agent result and the worker."""

from contextlib import closing
from datetime import datetime
from pathlib import Path
import sys
from unittest.mock import patch

import psycopg

from check_access import A, B, LEAD, portal
import native_reminders
import personal_agents
import staff_board
from workspace import VN


TASK = 'a15e1234567890deadbeef0123456789'


class Gateway:
    def __init__(self):
        self.calls = []

    def call(self, method, args):
        assert method == 'send'
        self.calls.append(args)


def verify_services():
    with closing(portal.db()) as c, c:
        c.execute("""INSERT INTO native_reminder_target VALUES (1,'trial-telegram','-123')
                     ON CONFLICT(id) DO UPDATE SET channel=excluded.channel,chat=excluded.chat""")
        c.execute("INSERT INTO jobs(id,title,brief,assignee,due,status) VALUES (?,?,?,?,?,'Đang làm')",
                  (TASK,'Agent và nhắc việc','Tài liệu nội bộ',A,'2031-06-09T14:00'))
        c.execute("INSERT INTO ai_connections(email,credential,model,notes) VALUES (?,?,?,?)",
                  (A,b'trial fixture only','trial model',''))
    with closing(portal.db()) as c:
        actors = {email:c.execute('SELECT * FROM people WHERE email=?',(email,)).fetchone() for email in (A,B,LEAD)}
        project = c.execute('SELECT * FROM projects WHERE id=1').fetchone()
        team = staff_board.project_uid(project)
        for email in (LEAD,A,B):
            try:
                rows = staff_board.rpc(c,actors[email],'teams.tasks.list',{'teamId':team})['tasks']
            except staff_board.Denied:
                assert email == B
            else:
                assert any(t['id'].replace('-','') == TASK for t in rows) == (email != B)
        job = c.execute('SELECT * FROM jobs WHERE id=?',(TASK,)).fetchone()
        agent_id = personal_agents.create(c,A,'Agent thử','Đọc task hiện tại')
        agent = personal_agents.find(c,A,agent_id)

        def run(*args, read_task, **kwargs):
            assert read_task()['brief'] == 'Tài liệu nội bộ'
            return 'Kết quả thử',None,('trial-run',A,'trial','trial','trial',1,2,None)

        with patch.object(personal_agents,'run',run):
            assert personal_agents.execute(c,portal.ROOT,A,agent,'Làm thử',job=job,
                                           authorize=lambda _:actors[A]) == 'Kết quả thử'
        assert c.execute('SELECT output FROM task_ai_results WHERE job_id=?',(TASK,)).fetchone()[0] == 'Kết quả thử'
    gateway = Gateway()
    for _ in range(2):
        with closing(portal.db()) as c:
            native_reminders.send_pending(c,{'chat':'-123','channel':'trial-telegram'},
                                          datetime(2031,6,9,12,0,tzinfo=VN),gateway)
    assert sum(TASK in call['message'] for call in gateway.calls) == 2  # Assigned and two-hour reminder.
    with closing(portal.db()) as c:
        states = c.execute('SELECT state FROM native_reminder_events WHERE job_id=?',(TASK,)).fetchall()
        assert states == [('unconfirmed',),('unconfirmed',)]
    print('PASS Teams project scope, agent tool and result, worker restart and receipt deduplication on PostgreSQL')


def verify_gateway_guard(dsn):
    with psycopg.connect(dsn) as connection:
        row = connection.execute('SELECT status,description FROM public.team_tasks WHERE id=%s::uuid',(TASK,)).fetchone()
        assert row == ('in_progress','/job/'+TASK)
        for statement in ('UPDATE public.team_tasks SET status=\'completed\' WHERE id=%s::uuid',
                          'DELETE FROM public.team_tasks WHERE id=%s::uuid'):
            try:
                with connection.transaction():
                    connection.execute(statement,(TASK,))
            except psycopg.errors.InsufficientPrivilege:
                continue
            raise AssertionError('A native writer modified a Fada task')
    print('PASS native database writer cannot overwrite or delete a Fada task')


if __name__ == '__main__':
    verify_services()
    verify_gateway_guard(Path(sys.argv[1]).read_text().strip())
