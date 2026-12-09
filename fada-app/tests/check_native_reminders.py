from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import portal
from native_reminders import confirm, pending_receipts, reminder_items, send_pending
from workspace import VN


class Gateway:
    def __init__(self, failure=None):
        self.sent=[]
        self.failure=failure

    def call(self, method, payload):
        assert method=='send'
        self.sent.append(payload)
        if self.failure:
            raise self.failure


with TemporaryDirectory() as folder:
    portal.ROOT=Path(folder)
    (portal.ROOT/'bootstrap-roles.json').write_text('{"lead":"lead@example.test","owners":["owner@example.test"]}')
    portal.initialize()
    now=datetime(2029,12,31,9,tzinfo=VN)
    job='a'*32
    with closing(portal.db()) as conn, conn:
        conn.execute("INSERT INTO native_reminder_target VALUES(1,'fixture-bot','-10012345')")
        conn.execute('UPDATE projects SET topic=19 WHERE id=1')
        conn.execute("""INSERT INTO jobs (id,title,brief,assignee,due,status,project_id)
                        VALUES (?,'[Task] @channel' || char(10) || 'Next line','Brief','a@example.test',
                                '2029-12-31T11:00','Đã giao',1)""",(job,))
        binding=dict(conn.execute('SELECT * FROM native_reminder_target').fetchone())
        conn.commit()
        first=Gateway(TimeoutError('ambiguous submit'))
        send_pending(conn,binding,now,first)
        assert len(first.sent)==1
        payload=first.sent[0]
        assert payload['to']=='-10012345:topic:19'
        assert 'Công việc · Task channel Next line' in payload['message']
        ref=pending_receipts(conn)[0]['reference']
        assert f'Mã đối soát · {ref}' in payload['message']

    with closing(portal.db()) as conn, conn:
        second=Gateway()
        send_pending(conn,binding,now,second)
        send_pending(conn,binding,now,second)
        assert len(second.sent)==1
        assert 'Còn tối đa 2 giờ' in second.sent[0]['message']
        assert not confirm(conn,ref,'foo','owner@example.test')
        assert confirm(conn,ref,'123','owner@example.test')
        assert not confirm(conn,ref,'124','owner@example.test')
        assert len(pending_receipts(conn))==1
        other_ref=pending_receipts(conn)[0]['reference']
        assert not confirm(conn,other_ref,'123','owner@example.test')
        conn.execute("UPDATE jobs SET due='2030-01-03T09:00',schedule_version=1 WHERE id=?",(job,))
        send_pending(conn,binding,now,second)
        assert len(second.sent)==2
        assert '03/01/2030 09:00' in second.sent[-1]['message']
        conn.execute("UPDATE jobs SET assignee='b@example.test',schedule_version=2 WHERE id=?",(job,))
        name,_,_=next(reminder_items(conn,now,binding['chat']))
        conn.execute("""INSERT INTO native_reminder_events(name,state,reference,job_id,channel,chat,topic,created)
                        VALUES (?,'submitting',?,?,'fixture-bot','-10012345',19,?)""",
                     (name,name[:16],job,int(now.timestamp())))
        conn.commit()

    with closing(portal.db()) as conn, conn:
        restarted=Gateway()
        send_pending(conn,binding,now+timedelta(minutes=6),restarted)
        assert not restarted.sent
        assert confirm(conn,name[:16],'125','owner@example.test')
        assert conn.execute('SELECT confirmed_by FROM native_reminder_events WHERE name=?',(name,)).fetchone()[0]=='owner@example.test'
        print('PASS fixed template, topic, timeout, restart, deduplication, deadline, reassignment and audited reconciliation')
