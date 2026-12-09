"""Run one live completion per designated staging member after explicit approval."""
from contextlib import closing
from contextlib import contextmanager
from datetime import datetime, timezone
from decimal import Decimal
from http.client import HTTPConnection
from pathlib import Path
import re
from urllib.parse import urlencode
from urllib.request import Request, urlopen
import hmac
import json
import os
import sys
import time

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import portal

MEMBERS={label:(email,os.environ.get('FADA_USAGE_TASK_'+label,label.lower()*32))
         for label,email in (('A','member-a@p2.test'),('B','member-b@p2.test'))}
LEAD='lead-usage@p2.test'
ORIGIN='http://localhost:14635'


def utc(timestamp=None):
    return (datetime.fromtimestamp(timestamp,timezone.utc) if timestamp is not None else
            datetime.now(timezone.utc)).isoformat()


def post(path,fields,cookie=''):
    with closing(HTTPConnection('127.0.0.1',14635,timeout=100)) as client:
        client.request('POST',path,urlencode(fields),
                       {'Cookie':cookie,'Origin':ORIGIN,'Content-Type':'application/x-www-form-urlencoded',
                        'X-Fada-Client':'native'})
        result=client.getresponse()
        result.read()
        return result.status,result.getheader('Set-Cookie','').split(';')[0]


def provider_totals(credentials):
    amounts={}
    for role,(kind,key) in credentials.items():
        if kind=='openrouter':
            try:
                request=Request('https://openrouter.ai/api/v1/key',headers={'Authorization':'Bearer '+key})
                with urlopen(request,timeout=12) as response:
                    amounts[role]=str(Decimal(str(json.load(response)['data']['usage'])))
            except (OSError,KeyError,ValueError):
                amounts[role]=None
    return amounts


@contextmanager
def exclusive_run(root):
    from fcntl import LOCK_EX, LOCK_NB, flock

    with (root/'.live-usage.lock').open('ab') as lock:
        try:
            flock(lock,LOCK_EX|LOCK_NB)
        except BlockingIOError:
            raise SystemExit('A live usage check is already running') from None
        yield


def wait_for_members(seconds):
    deadline=time.monotonic()+seconds
    while True:
        with closing(portal.db()) as db:
            qualified={email for email, in db.execute('''
                SELECT c.email FROM ai_connections c JOIN people p USING(email)
                WHERE p.role='member' AND p.email NOT IN (SELECT email FROM locked_people)
            ''')}
        missing=[label for label,(email,_) in MEMBERS.items() if email not in qualified]
        if not missing:
            return
        if time.monotonic()>=deadline:
            raise SystemExit('No model called. Awaiting saved credentials: '+', '.join(missing))
        time.sleep(min(5,max(0,deadline-time.monotonic())))


if __name__=='__main__':
    import argparse

    parser=argparse.ArgumentParser()
    parser.add_argument('--run',action='store_true',required=True)
    parser.add_argument('--wait-seconds',type=int,default=0)
    args=parser.parse_args()
    if not 0<=args.wait_seconds<=900:
        parser.error('--wait-seconds must be between 0 and 900')
    root=portal.ROOT.resolve()
    if not root.parent.name.startswith('pr2-usage.') or root.name!='fixture':
        raise SystemExit('This test runs only in the isolated PR2 fixture')
    with exclusive_run(root),closing(portal.db()) as db:
        if args.wait_seconds:
            print(json.dumps({'phase':'waiting','utc':utc(),'wait_seconds':args.wait_seconds}),flush=True)
        wait_for_members(args.wait_seconds)
        credentials={}
        agents={}
        for label,(email,task) in MEMBERS.items():
            assert re.fullmatch(r'[0-9a-f]{32}',task)
            job=db.execute('SELECT assignee,status FROM jobs WHERE id=?',(task,)).fetchone()
            profile=db.execute('SELECT provider,credential FROM ai_connections WHERE email=?',(email,)).fetchone()
            agent=db.execute('SELECT id FROM personal_agents WHERE email=?',(email,)).fetchone()
            if not profile or not agent:
                raise SystemExit(f'Member {label} must connect a credential first')
            if not job or job['assignee']!=email or job['status'] not in ('Đã giao','Đang làm'):
                raise SystemExit(f'Member {label} requires an active assigned test task')
            credentials[label]=profile['provider'],portal.cipher(root).decrypt(profile['credential']).decode()
            agents[label]=agent['id']
        if hmac.compare_digest(credentials['A'][1],credentials['B'][1]):
            raise SystemExit('The two Member credentials must be distinct')
        lead=db.execute('SELECT provider,credential FROM ai_connections WHERE email=?',(LEAD,)).fetchone()
        if lead:
            credentials['Lead']=lead['provider'],portal.cipher(root).decrypt(lead['credential']).decode()
            if any(hmac.compare_digest(credentials['Lead'][1],credentials[label][1]) for label in MEMBERS):
                raise SystemExit('Lead and Member credentials must be distinct')
        password=os.environ['FADA_USAGE_FIXTURE_PASSWORD']
        before=provider_totals(credentials)
        print(json.dumps({'phase':'before','utc':utc(),'openrouter_usage':before}),flush=True)
        results={}
        for role,(email,task) in MEMBERS.items():
            marker=root/('.live-attempt-'+role)
            if marker.exists():
                print(f'Member {role}: previous live attempt retained; no automatic retry',flush=True)
                continue
            status,cookie=post('/join',{'action':'password','email':email,'password':password})
            if status!=200 or not cookie:
                raise SystemExit(f'Member {role} staging login failed')
            status,_=post('/job/'+task,{'decision':'start'},cookie)
            if status!=200:
                raise SystemExit(f'Member {role} could not accept the staging task')
            with marker.open('x') as file:
                file.write(utc())
            status,_=post('/ai/agents/'+agents[role],{'action':'run','task':task,'mode':'work'},cookie)
            results[role]=status
            print(json.dumps({'member':role,'provider':credentials[role][0],'portal_status':status}),flush=True)
            if status==200:
                status,_=post('/ai/agents/'+agents[role],{'action':'prepare','task':task,'mode':'work'},cookie)
                assert status==200
                draft=db.execute('SELECT content FROM task_drafts WHERE job_id=? AND email=?',(task,email)).fetchone()
                assert draft and draft['content']
                status,_=post('/job/'+task,{'draft':draft['content']},cookie)
                assert status==200
        after=provider_totals(credentials)
        print(json.dumps({'phase':'after','utc':utc(),'openrouter_usage':after}),flush=True)
        for role,(email,task) in MEMBERS.items():
            for row in db.execute('SELECT run_id,model,started,finished,tokens FROM personal_ai_usage WHERE email=? ORDER BY started',(email,)):
                print(json.dumps({'member':role,'run_id':row['run_id'],'model':row['model'],'start_utc':utc(row['started']),
                                  'end_utc':utc(row['finished']),'gateway_tokens':row['tokens']}))
        lead_runs=db.execute('SELECT count(*) FROM personal_ai_usage WHERE email=?',(LEAD,)).fetchone()[0]
        print(json.dumps({'lead_gateway_calls':lead_runs,'lead_usage_locally_checked':'Lead' in before and before['Lead'] is not None}))
        assert all(status==200 for status in results.values())
