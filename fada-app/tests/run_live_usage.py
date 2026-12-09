"""Run one live completion per designated staging member after explicit approval."""
from contextlib import closing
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


if __name__=='__main__':
    if '--run' not in sys.argv:
        raise SystemExit('Use --run after the two staging members have connected')
    root=portal.ROOT.resolve()
    if not root.parent.name.startswith('pr2-usage.') or root.name!='fixture':
        raise SystemExit('This test runs only in the isolated PR2 fixture')
    with closing(portal.db()) as db:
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
            marker.write_text(utc())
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
