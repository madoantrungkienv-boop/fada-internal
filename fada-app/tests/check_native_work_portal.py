"""Exercise the browser-facing task actions with the GoClaw result simulated separately."""

from contextlib import closing
import json
from threading import Thread
from unittest.mock import patch
from uuid import uuid4

from check_access import A, B, LEAD, portal, seed
from check_team_tasks_trial import create, login, request


def verify():
    seed()
    with portal.ThreadingHTTPServer(('127.0.0.1',0),portal.Portal) as server:
        port=server.server_port
        portal.ORIGIN=f'http://localhost:{port}'
        thread=Thread(target=server.serve_forever,daemon=True)
        thread.start()
        try:
            lead, member, other=(login(port,email) for email in (LEAD,A,B))
            task=create(port,lead)
            request(port,task,303,cookie=member,form={'decision':'start'})
            form={'mode':'work','agent':str(uuid4()),'skill':'fixture-skill'}
            run=task+'/run-goclaw'
            request(port,run,404,cookie=other,form=form)
            request(port,run,409,cookie=member,form=form)
            with closing(portal.db()) as c,c:
                c.executemany("INSERT INTO ai_connections(email,credential,model,notes) VALUES (?,?,'mock','')",
                              [(A,b'fixture-member'),(LEAD,b'fixture-lead')])

            def response(c,root,email,connection,messages,*,authorize,read_task,native_task):
                assert not messages and authorize(c)['email']==email
                assert connection['email']==email and native_task['agent_id']==form['agent']
                assert read_task()['id']==task[5:]
                payload=json.loads(native_task['message'])
                assert payload['brief']=='Brief thử có tiếng Việt'
                if email==LEAD:
                    assert payload['submitted_result']=='Bản nháp từ GoClaw'
                return ('Bản nháp từ GoClaw' if email==A else 'Rà soát từ GoClaw',3,
                        (uuid4().hex,email,str(uuid4()),'fixture','mock',1,2,3))

            with patch.object(portal.goclaw_work.company_inference,'run',response):
                request(port,run,204,cookie=member,form=form)
                _, body=request(port,'/v1/fada/job/'+task[5:],200,cookie=member)
                assert json.loads(body)['draft']=='Bản nháp từ GoClaw'
                request(port,task,303,cookie=member,form={'draft':'Bản nháp từ GoClaw','revision':0,'assignment_version':0})
                _, body=request(port,'/v1/fada/report',200,cookie=lead)
                assert any(row['id']==task[5:] and row['revision']==1 for row in json.loads(body)['pending'])
                request(port,run,204,cookie=lead,form=form|{'mode':'review'})
                _, body=request(port,'/v1/fada/job/'+task[5:],200,cookie=lead)
                assert json.loads(body)['ai']=='Rà soát từ GoClaw'
                request(port,task,303,cookie=lead,form={'decision':'approve','revision':1})
        finally:
            server.shutdown()
            thread.join()
    print('PASS Lead assigns, Member runs and submits, Lead receives and reviews the same revision; manual work allowed before connection')


if __name__=='__main__':
    verify()
