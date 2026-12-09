"""Pinned staging gateway integration. Upstream completions are simulated unless live mode is selected."""
from contextlib import closing, contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread
from http.client import HTTPConnection
import shutil
import sqlite3
from urllib.parse import urlencode
from urllib.error import HTTPError
import json
import os
import secrets
import sys
from cryptography.fernet import Fernet

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import ai_lifecycle as lifecycle
import goclaw_bridge as bridge
import personal_agents
import portal
from access_policy import change_account_access
from native_gateway import access
from personal_ai import cipher
from personal_tenants import provision_actor,TenantDirectory
from task_pipeline import StaleRun

STAGE=Path(sys.argv[1]).resolve()
assert STAGE.parent==Path('/opt/fada') and STAGE.name.startswith('native-staging.')
port=int(os.environ.get('FADA_GOCLAW_PORT','14631'))
assert port in (14631,14645)
os.environ['FADA_GOCLAW_PORT']=str(port)
tag=secrets.token_hex(5)
A,B,LEAD,OWNER=(f'{label}-{tag}@p2.test' for label in ('a','b','lead','owner'))


with TemporaryDirectory() as directory:
    root=Path(directory)
    portal.ROOT=root
    (root/'.env').write_text('FADA_GATEWAY_TOKEN='+access(STAGE)+'\n')
    (root/'ai-encryption.key').write_bytes(Fernet.generate_key())
    (root/'bootstrap-roles.json').write_text(json.dumps({'lead':LEAD,'owners':[OWNER],'admins':[A,B]}))
    portal.initialize()
    calls=[]
    reached=Event()
    release=Event()
    original_lease=bridge.lease
    blocked_email=None

    @contextmanager
    def staged_lease(root,port,scope,*,admin=False):
        with original_lease(root,port,scope,admin=admin) as call:
            def scoped(path,body=None,**options):
                if path!='/v1/chat/completions':
                    return call(path,body,**options)
                expected='fixture-a' if scope.gateway_user==portal.identity(A) else 'fixture-b'
                assert expected in body['messages'][0]['content']
                calls.append(scope.tenant_id)
                if blocked_email and scope.gateway_user==portal.identity(blocked_email):
                    reached.set()
                    assert release.wait(15)
                return {'id':'chatcmpl-'+secrets.token_hex(4),'choices':[{'message':{'content':'Kết quả thử'}}],
                        'usage':{'total_tokens':7}}
            yield scoped

    bridge.lease=staged_lease

    def install(c,email,label,provider):
        lifecycle.retire(c,email)
        c.execute('''INSERT OR REPLACE INTO ai_connections(email,credential,model,notes,provider)
                     VALUES (?,?,?,?,?)''',(email,cipher(root).encrypt(('sk-fixture-'+label).encode()),
                                            'gpt-4.1-mini' if provider=='openai' else 'openai/gpt-4.1-mini',label,provider))
        c.commit()

    def run(email,agent_id,skill=False):
        with closing(portal.db()) as c,c:
            row=personal_agents.find(c,email,agent_id)
            return personal_agents.execute(c,root,email,row,'Kiểm thử',
                                           skill={'email':email,'id':'fixture-skill','instructions':'Use fixture text'} if skill else None)

    with closing(portal.db()) as c,c:
        install(c,A,'fixture-a','openai')
        install(c,B,'fixture-b','openrouter')
        a=personal_agents.create(c,A,'Agent A','Thử nghiệm A')
        b=personal_agents.create(c,B,'Agent B','Thử nghiệm B')
        first_provider=lifecycle.provider_name(A,lifecycle.connection(c,A)['credential'])
        assert run(A,a,skill=True)=='Kết quả thử'
        assert run(B,b)=='Kết quả thử'
        scopes={r['email']:r['tenant_id'] for r in c.execute('SELECT * FROM personal_ai_tenants')}
        assert scopes[A]!=scopes[B] and LEAD not in scopes and len(set(calls))==2
        for address,private_agent in ((A,b),(B,a)):
            assert personal_agents.find(c,address,private_agent) is None
        usage=dict(c.execute('SELECT email,sum(tokens) FROM personal_ai_usage GROUP BY email'))
        assert usage=={A:7,B:7}
        print('PASS scoped provisioning and real gateway agent/skill APIs; completions simulated for A and B')

        blocked_email=A
        errors=[]
        def inflight():
            try:
                run(A,a)
            except Exception as error:
                errors.append(error)
        running=Thread(target=inflight)
        running.start()
        assert reached.wait(15)
        install(c,A,'fixture-a-next','openai')
        release.set()
        running.join(15)
        assert len(errors)==1 and isinstance(errors[0],StaleRun)
        assert c.execute('SELECT count(*) FROM personal_ai_usage WHERE email=?',(A,)).fetchone()[0]==1
        blocked_email=None
        assert run(A,a)=='Kết quả thử'

        original_cleanup_lease=lifecycle.lease
        @contextmanager
        def unavailable(*args,**kwargs):
            raise OSError('fixture temporary timeout')
            yield
        lifecycle.lease=unavailable
        lifecycle.cleanup(c,root,email=A)
        assert c.execute('SELECT retired FROM personal_ai_resources WHERE provider=?',(first_provider,)).fetchone()[0]==1
        lifecycle.lease=original_cleanup_lease
        lifecycle.cleanup(c,root,email=A)
        assert c.execute('SELECT retired FROM personal_ai_resources WHERE provider=?',(first_provider,)).fetchone()[0]==2
        scope=provision_actor(c,TenantDirectory(root,port),A)
        with original_lease(root,port,scope,admin=True) as call:
            assert not next(p for p in call('/v1/providers')['providers'] if p['name']==first_provider)['enabled']
        print('PASS key rotation blocks old results; failed cleanup retries and disables the native provider')

        lifecycle.disconnect(c,A)
        c.commit()
        assert run(A,a) is None
        install(c,A,'fixture-a-lock','openai')
        reached.clear()
        release.clear()
        errors.clear()
        blocked_email=A
        running=Thread(target=inflight)
        running.start()
        assert reached.wait(15)
        c.execute('BEGIN IMMEDIATE')
        owner=c.execute('SELECT * FROM people WHERE email=?',(OWNER,)).fetchone()
        assert change_account_access(c,owner,A,'lock')==204
        lifecycle.disconnect(c,A)
        c.commit()
        release.set()
        running.join(15)
        assert len(errors)==1 and isinstance(errors[0],StaleRun)
        lifecycle.cleanup(c,root,email=A)
        assert run(A,a) is None
        assert run(B,b)=='Kết quả thử'
        print('PASS disconnect and lock block new runs, discard in-flight results, and leave B operational')

        sessions={email:portal.redeem(portal.invite(email).split('#',1)[1]) for email in (B,LEAD,OWNER)}
        c.execute('INSERT INTO project_managers VALUES (1,?)',(LEAD,))
        c.commit()
        with portal.ThreadingHTTPServer(('127.0.0.1',0),portal.Portal) as server:
            Thread(target=server.serve_forever,daemon=True).start()

            def post(path,email,fields,expected=200):
                with closing(HTTPConnection('127.0.0.1',server.server_port,timeout=20)) as client:
                    client.request('POST',path,urlencode(fields),{
                        'Content-Type':'application/x-www-form-urlencoded','X-Fada-Client':'native',
                        'Origin':portal.ORIGIN,'Cookie':portal.COOKIE+'='+sessions[email]})
                    response=client.getresponse()
                    body=response.read()
                    assert response.status==expected,(path,response.status)
                    assert b'sk-fixture-' not in body
                    return body

            task=json.loads(post('/jobs',LEAD,{'title':'AI lifecycle','brief':'Complete the fixture',
                        'assignee':B,'project':'1','due':'2030-01-01T09:00'}))['location']
            task_id=task.rsplit('/',1)[1]
            post(task,B,{'decision':'start'})
            endpoint='/ai/agents/'+b
            action={'action':'run','mode':'work','task':task_id}

            @contextmanager
            def upstream_denied(*args,**kwargs):
                with staged_lease(*args,**kwargs) as call:
                    def scoped(path,body=None,**options):
                        if path=='/v1/chat/completions':
                            raise HTTPError(path,401,'fixture key rejected',{},None)
                        return call(path,body,**options)
                    yield scoped

            bridge.lease=upstream_denied
            post(endpoint,B,action,expected=502)
            assert c.execute('SELECT count(*) FROM task_ai_results WHERE job_id=?',(task_id,)).fetchone()[0]==0
            bridge.lease=staged_lease
            assert json.loads(post(endpoint,B,{**action,'inline':'yes'}))['location']==task
            post(endpoint,B,{**action,'action':'prepare'})
            draft=c.execute('SELECT content FROM task_drafts WHERE job_id=? AND email=?',(task_id,B)).fetchone()[0]
            post(task,B,{'draft':draft,'revision':0,'assignment_version':0})
            post(task,LEAD,{'decision':'approve','revision':'1'})
            assert c.execute('SELECT status FROM jobs WHERE id=?',(task_id,)).fetchone()[0]=='Đã duyệt'
            assert c.execute('SELECT count(*) FROM personal_ai_usage WHERE email=?',(LEAD,)).fetchone()[0]==0
            print('PASS Portal HTTP: simulated upstream 401, no saved run, then assign → accept → run → submit → approve')

            def workflow():
                a2='replacement-'+secrets.token_hex(5)+'@p2.test'
                with closing(portal.db()) as active,active:
                    active.execute("INSERT OR IGNORE INTO people VALUES (?,'member')",(a2,))
                sessions[a2]=portal.redeem(portal.invite(a2).split('#',1)[1])
                with closing(portal.db()) as active,active:
                    install(active,a2,'fixture-b','openrouter')
                    actor_id=personal_agents.create(active,a2,'Replacement agent','Fixture')
                task=json.loads(post('/jobs',LEAD,{'title':'Portal workflow','brief':'Complete the fixture',
                      'assignee':B,'project':'1','due':'2030-01-01T09:00'}))['location']
                task_id=task.rsplit('/',1)[1]
                post(task,B,{'decision':'start'})
                options={'action':'run','mode':'work','task':task_id}
                post(endpoint,B,options)
                post(endpoint,B,{**options,'action':'prepare'})
                post(task,LEAD,{'decision':'schedule','assignee':B,'due':'2030-01-02T10:00'})
                with closing(portal.db()) as active:
                    assert active.execute('SELECT due,status,schedule_version,assignment_version FROM jobs WHERE id=?',
                                          (task_id,)).fetchone()[:]==('2030-01-02T10:00','Đang làm',1,0)
                post(task,LEAD,{'decision':'schedule','assignee':a2,'due':'2030-01-02T10:00'})
                post(task,B,{'draft':'B can no longer submit'},expected=404)
                post(task,a2,{'decision':'start'})
                with closing(portal.db()) as active:
                    assert active.execute('SELECT assignee,status,schedule_version,assignment_version FROM jobs WHERE id=?',
                                          (task_id,)).fetchone()[:]==(a2,'Đang làm',2,1)
                replaced_endpoint='/ai/agents/'+actor_id
                post(replaced_endpoint,a2,options)
                post(replaced_endpoint,a2,{**options,'action':'prepare'})
                with closing(portal.db()) as active:
                    draft=active.execute('SELECT content FROM task_drafts WHERE job_id=? AND email=? AND assignment_version=1',
                                         (task_id,a2)).fetchone()
                    assert draft and draft[0]
                post(task,a2,{'draft':draft[0],'revision':0,'assignment_version':1})
                post(task,LEAD,{'decision':'changes','revision':'1','note':'Sửa nội dung'})
                post(task,a2,{'draft':'Bản nộp đã sửa','revision':1,'assignment_version':1})
                post(task,LEAD,{'decision':'approve','revision':'1'},expected=409)
                post(task,LEAD,{'decision':'approve','revision':'2'})
                post(task,LEAD,{'decision':'complete','revision':'2'})
                with closing(portal.db()) as active:
                    assert active.execute('SELECT status,revision,draft FROM jobs WHERE id=?',(task_id,)).fetchone()[:]==(
                        'Hoàn thành',2,'Bản nộp đã sửa')
                return task_id

            completed=workflow()
            print('PASS Portal HTTP: due change, reassignment, member access, edit request, stale review 409, current approval and completion')
            restored=root/'restored'
            restored.mkdir(mode=0o700)
            for filename in ('.env','ai-encryption.key','bootstrap-roles.json'):
                shutil.copy2(root/filename,restored/filename)
            with closing(portal.db()) as source,closing(sqlite3.connect(restored/'portal.sqlite3')) as snapshot:
                source.backup(snapshot)
                assert snapshot.execute('PRAGMA integrity_check').fetchone()[0]=='ok'
            portal.ROOT=restored
            portal.initialize()
            with closing(portal.db()) as active:
                assert active.execute('SELECT status FROM jobs WHERE id=?',(completed,)).fetchone()[0]=='Hoàn thành'
            workflow()
            portal.ROOT=root
            with closing(portal.db()) as active:
                assert active.execute("SELECT count(*) FROM jobs WHERE title='Portal workflow'").fetchone()[0]==1
            print('PASS SQLite backup, isolated restore with encryption key, full HTTP workflow on restore, rollback to previous data directory')
            server.shutdown()
