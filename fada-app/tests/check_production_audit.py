"""Exercise Fada's account and task mutations against a disposable PostgreSQL copy."""

from contextlib import closing
import json
from threading import Thread
from unittest.mock import patch
from urllib.parse import urlsplit
from uuid import uuid4

from check_access import A, B, LEAD, OWNER, portal
from check_team_tasks_trial import create, login, request


def verify():
    with closing(portal.db()) as c:
        assert c.execute('SELECT current_database()').fetchone()[0]=='work_fixture'
    email, other=(f'audit-{uuid4().hex}@example.invalid' for _ in range(2))
    with portal.ThreadingHTTPServer(('127.0.0.1',0),portal.Portal) as server:
        port=server.server_port
        portal.ORIGIN=f'http://localhost:{port}'
        thread=Thread(target=server.serve_forever,daemon=True)
        thread.start()
        try:
            owner, lead, member, unauthorized=(login(port,account) for account in (OWNER,LEAD,A,B))
            invitation={'email':email,'role':'member','action':'invite_email'}
            with patch.object(portal,'send_login') as mail:
                request(port,'/team',403,cookie=member,form=invitation)
                mail.assert_not_called()
                _, body=request(port,'/team',201,cookie=owner,form=invitation)
                assert 'đã tiếp nhận lời mời' in body.decode()
                target, link, _ = mail.call_args.args
                assert target==email and mail.call_args.kwargs=={'invitation':True}
                sent=mail.call_count
                request(port,'/team',201,cookie=owner,form=invitation|{'email':other,'action':'invite_link'})
                assert mail.call_count==sent
                mail.side_effect=TimeoutError('mail fixture timeout')
                _, body=request(port,'/team',201,cookie=owner,form=invitation|{'email':other})
                assert 'Chưa xác nhận gửi được email' in body.decode() and '<pre>' in body.decode()
            token=urlsplit(link).fragment
            headers,_=request(port,'/join',303,form={'key':token})
            recipient=headers['Set-Cookie'].split(';',1)[0]
            request(port,'/join',403,form={'key':token})
            _, data=request(port,'/v1/fada/session',200,cookie=recipient)
            assert json.loads(data)['email']==email

            for _ in range(2):
                request(port,'/team',303,cookie=owner,form={'email':email,'action':'lock'})
                request(port,'/v1/fada/session',401,cookie=recipient)
                request(port,'/team',303,cookie=owner,form={'email':email,'action':'unlock'})
            with closing(portal.db()) as c:
                assert portal.ai_lifecycle.epoch(c,email)==2

            task=create(port,lead)
            checklist=task+'/checklist'
            request(port,checklist,404,cookie=unauthorized,form={'step_1':'yes'})
            request(port,checklist,303,cookie=member,form={'step_0':'yes','step_2':'yes'})
            with closing(portal.db()) as c:
                assert c.execute('SELECT step FROM job_checklist WHERE job_id=? ORDER BY step',(task[5:],)).fetchall()==[(0,),(2,)]
            request(port,checklist,303,cookie=member,form={'step_0':'no'})
            request(port,task,409,cookie=member,form={'draft':'Thiếu phiên bản'})
            request(port,task,303,cookie=lead,form={'decision':'schedule','assignee':B,'due':'2030-08-02T10:00'})
            request(port,task,404,cookie=member,form={'draft':'Người phụ trách cũ','revision':0,'assignment_version':0})
            request(port,task,409,cookie=unauthorized,form={'draft':'Bản lỗi thời','revision':0,'assignment_version':0})
            request(port,task,303,cookie=unauthorized,form={'draft':'Bản nộp mới','revision':0,'assignment_version':1})
            request(port,task,303,cookie=lead,form={'decision':'approve','revision':1})
            request(port,task,303,cookie=lead,form={'decision':'complete','revision':1})
            headers,_=request(port,'/ai/openrouter/callback?state=fixture&code=fixture',200)
            assert headers.get_all('Referrer-Policy')==['same-origin']
        finally:
            server.shutdown()
            thread.join()
    print('PASS PostgreSQL invitation email and fallback, one-time login, Owner approval, account lock twice, checklist, stale task versions, OpenRouter form headers')


if __name__=='__main__':
    verify()
