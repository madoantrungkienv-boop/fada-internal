from contextlib import closing, contextmanager
from http.client import HTTPConnection
from pathlib import Path
from urllib.parse import urlencode,urlsplit
import base64
import json
import os
import secrets
import socket
import sqlite3
import sys
import time

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import portal
from native_gateway import Gateway


ORIGIN=os.environ.get('FADA_TEST_ORIGIN','http://localhost:14632')
PORT=urlsplit(ORIGIN).port
DB=portal.ROOT/'portal.sqlite3'
OWNER,LEAD,A,B=('owner@p0.test','lead@p0.test','a@p0.test','b@p0.test')
PASSWORD='Isolated RBAC fixture 2026!'
PRIVATE='b'*32
FILE='c'*32
AGENT='d'*32
SKILL='f'*32


def seed():
    assert not DB.exists(), 'Use a fresh staging data directory'
    (portal.ROOT/'bootstrap-roles.json').write_text(json.dumps(
        {'lead':LEAD,'admins':[A,B],'owners':[OWNER]}))
    with closing(sqlite3.connect(DB)) as c,c:
        c.executescript("""CREATE TABLE people (email TEXT PRIMARY KEY, role TEXT NOT NULL);
                          CREATE TABLE sessions (digest TEXT PRIMARY KEY, email TEXT NOT NULL, expires INTEGER NOT NULL);
                          CREATE TABLE projects (id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL, topic INTEGER);
                          CREATE TABLE project_managers (project_id INTEGER NOT NULL,email TEXT NOT NULL,PRIMARY KEY(project_id,email));
                          CREATE TABLE jobs (id TEXT PRIMARY KEY,title TEXT NOT NULL,brief TEXT NOT NULL,assignee TEXT NOT NULL,
                            due TEXT NOT NULL,status TEXT NOT NULL,revision INTEGER NOT NULL DEFAULT 0,draft TEXT NOT NULL DEFAULT '');""")
        c.executemany('INSERT INTO people VALUES (?,?)',[(OWNER,'lead'),(LEAD,'lead'),(A,'admin'),(B,'admin')])
        c.execute("INSERT INTO projects VALUES (1,'Trong phạm vi',NULL),(2,'Ngoài phạm vi',NULL)")
        c.execute('INSERT INTO project_managers VALUES (1,?)',(LEAD,))
        c.execute("INSERT INTO sessions VALUES ('legacy-owner',?,unixepoch()+3600)",(OWNER,))
        c.execute("INSERT INTO jobs VALUES (?,?,?,?,'2030-01-01T09:00','Chờ duyệt',1,'Legacy result')",
                  ('e'*32,'Legacy job','Legacy brief',A))
    with closing(sqlite3.connect(DB)) as source,closing(sqlite3.connect(portal.ROOT/'before-pr1.sqlite3')) as snapshot:
        source.backup(snapshot)
    portal.initialize()
    portal.initialize()
    with closing(portal.db()) as c,c:
        assert [c.execute('SELECT role FROM people WHERE email=?',(email,)).fetchone()[0]
                for email in (OWNER,LEAD,A,B)]==['owner','lead','member','member']
        assert c.execute('SELECT count(*) FROM project_managers').fetchone()[0]==1
        assert c.execute("SELECT count(*) FROM sessions WHERE digest='legacy-owner'").fetchone()[0]==0
        assert c.execute('SELECT draft FROM jobs WHERE id=?',('e'*32,)).fetchone()[0]=='Legacy result'
        for email in (OWNER,LEAD,A,B):
            portal.account_password.set_password(c,email,PASSWORD)
        c.execute("""INSERT INTO jobs(id,title,brief,assignee,due,status,project_id)
                     VALUES (?,'Private task','Private brief',?,'2030-01-01T09:00','Đã giao',2)""",(PRIVATE,B))
        c.execute('INSERT INTO attachments VALUES (?,?,?,?)',(FILE,PRIVATE,'secret.txt',b'fixture only'))
        add_private_resources(c)
    print('PASS legacy migration: roles, existing project grant, bootstrap session revoked; second run stable')


def check_rollback():
    with closing(sqlite3.connect(portal.ROOT/'before-pr1.sqlite3')) as source, closing(sqlite3.connect(':memory:')) as rollback:
        source.backup(rollback)
        assert rollback.execute('PRAGMA quick_check').fetchone()[0]=='ok'
        assert rollback.execute('SELECT role FROM people WHERE email=?',(A,)).fetchone()[0]=='admin'
        assert rollback.execute('SELECT draft FROM jobs WHERE id=?',('e'*32,)).fetchone()[0]=='Legacy result'
        assert rollback.execute('SELECT email FROM project_managers WHERE project_id=1').fetchone()[0]==LEAD
        assert not rollback.execute("SELECT 1 FROM sqlite_master WHERE name='access_audit'").fetchone()
    print('PASS rollback rehearsal: restored pre-PR1 database into a disposable target')


def add_private_resources(c):
    c.execute("""INSERT OR IGNORE INTO personal_agents VALUES (?,?,'Private agent','Private instructions','',unixepoch())""",(AGENT,B))
    c.execute("""INSERT OR IGNORE INTO personal_skills VALUES (?,?,'Private skill','Private instructions',unixepoch())""",(SKILL,B))


def request(path,cookie='',form=None,expected=200,headers=None):
    headers={'Cookie':cookie,'Origin':ORIGIN,**(headers or {})}
    if form is not None:
        headers['Content-Type']='application/x-www-form-urlencoded'
    with closing(HTTPConnection('127.0.0.1',PORT,timeout=20)) as connection:
        connection.request('POST' if form is not None else 'GET',path,
                           urlencode(form) if form is not None else None,headers)
        response=connection.getresponse()
        body=response.read()
        assert response.status==expected,(path,expected,response.status)
        assert portal.gateway_access.access(portal.ROOT).encode() not in body
        return response.headers,body


def login(email):
    headers,_=request('/join',form={'action':'password','email':email,'password':PASSWORD},expected=303)
    assert 'HttpOnly' in headers['Set-Cookie'] and 'Secure' in headers['Set-Cookie']
    return headers['Set-Cookie'].split(';')[0]


@contextmanager
def websocket(cookie,expected=101):
    with socket.create_connection(('127.0.0.1',PORT),timeout=5) as sock,sock.makefile('rb') as stream:
        key=base64.b64encode(secrets.token_bytes(16)).decode()
        sock.sendall((f'GET /ws HTTP/1.1\r\nHost: localhost:{PORT}\r\nOrigin: {ORIGIN}\r\nCookie: {cookie}\r\n'
                      f'Connection: Upgrade\r\nUpgrade: websocket\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n').encode())
        assert int(stream.readline().split()[1])==expected
        while stream.readline() not in (b'\r\n',b''):
            pass
        client=Gateway(PORT,'','')
        client.sock,client.reader=sock,stream
        yield client


def rpc(client,method,params=None):
    client.sequence+=1
    client.write_frame(1,json.dumps({'type':'req','id':str(client.sequence),'method':method,'params':params or {}}).encode())
    return client.receive()


def check():
    owner,lead,a,b=(login(email) for email in (OWNER,LEAD,A,B))
    request('/v1/fada/session',expected=401)
    request('/goclaw/access',owner,expected=410)
    request('/v1/config',owner,expected=403)
    request('/v1/agents',owner)
    request('/v1/channels/instances',lead,expected=403,headers={'Authorization':'Bearer supplied','X-GoClaw-User-Id':'system'})
    request('/v1/sessions',lead,expected=403)
    request('/v1/fada/team',lead,expected=403)
    request('/team',lead,form={'action':'promote','email':A},expected=403)
    request('/team',owner,form={'action':'lock','email':OWNER},expected=409)
    request('/v1/fada/job/'+PRIVATE,a,expected=404)
    request('/attachment/'+FILE,a,expected=404)
    request('/job/'+PRIVATE,a,form={'decision':'start'},expected=404)
    request('/v1/fada/job/'+PRIVATE,lead,expected=404)
    request('/v1/fada/job/'+PRIVATE,b)
    request('/attachment/'+FILE,b)
    payload={'title':'Scoped test','brief':'Fixture','due':'2030-01-01T09:00','assignee':A}
    request('/jobs',lead,form={**payload,'project':2},expected=403)
    headers,_=request('/jobs',lead,form={**payload,'project':1},expected=303)
    job=headers['Location']
    request(job,a,form={'decision':'start'},expected=303)
    request(job,a,form={'draft':'Fixture submission','revision':0,'assignment_version':0},expected=303)
    request(job,lead,form={'decision':'approve','revision':'1'},expected=303)
    _,board=request('/v1/fada/board',lead)
    assert b'Private task' not in board
    with websocket('',403):
        pass
    with websocket(owner) as socket_owner:
        assert rpc(socket_owner,'connect',{'user_id':'system'})['payload']['role']=='owner'
        assert rpc(socket_owner,'agents.list')['ok']
        assert not rpc(socket_owner,'api_keys.create')['ok']
    with websocket(lead) as socket_lead:
        assert rpc(socket_lead,'connect',{'user_id':'system','tenant_id':'master'})['payload']['role']=='operator'
        denied=rpc(socket_lead,'chat.history',{'user_id':B})
        assert not denied['ok'] and denied['error']['code']=='UNAUTHORIZED'
        request('/team',owner,form={'action':'demote','email':LEAD},expected=303)
        request('/v1/fada/session',lead,expected=401)
        assert_closed(socket_lead)
    with websocket(lead,403):
        pass
    new_lead=login(LEAD)
    assert json.loads(request('/v1/fada/session',new_lead)[1])['role']=='member'
    with websocket(a) as socket_a:
        assert rpc(socket_a,'connect')['ok']
        request('/team',owner,form={'action':'lock','email':A},expected=303)
        request('/v1/fada/session',a,expected=401)
        assert_closed(socket_a)
    with websocket(a,403):
        pass
    request('/team',owner,form={'action':'unlock','email':A},expected=303)
    request('/team',owner,form={'action':'promote','email':A},expected=303)
    with closing(portal.db()) as c:
        events=[tuple(r) for r in c.execute("SELECT actor,subject,action FROM access_audit ORDER BY id")]
        for event in [(OWNER,LEAD,'demote'),(OWNER,A,'lock'),(OWNER,A,'unlock'),(OWNER,A,'promote')]:
            assert event in events
        assert c.execute('SELECT status FROM jobs WHERE id=?',(PRIVATE,)).fetchone()[0]=='Đã giao'
        assert c.execute('SELECT count(*) FROM jobs WHERE project_id=2').fetchone()[0]==1
        assert c.execute('SELECT count(*) FROM project_managers').fetchone()[0]==1
    print('PASS HTTP/WS: scoped job lifecycle, denied writes unchanged, Owner role audit, revocation, no gateway token')


def assert_closed(client):
    started=time.monotonic()
    client.sock.settimeout(3)
    assert client.reader.read(1)==b''
    elapsed=time.monotonic()-started
    print(f'PASS idle socket invalidated in {elapsed:.3f}s after HTTP revocation check')


def check_private_resources():
    with closing(portal.db()) as c,c:
        add_private_resources(c)
    # The core test promotes A and demotes the former Lead.
    lead,member=login(A),login(LEAD)
    target=login(B)
    for label,item in (('agents',AGENT),('skills',SKILL)):
        request(f'/v1/fada/{label}/{item}',target)
        for restricted in (lead,member):
            request(f'/v1/fada/{label}/{item}',restricted,expected=404)
            request(f'/ai/{label}/{item}',restricted,
                    form={'action':'save','name':'Unauthorised change','instructions':'fixture'},expected=404)
    with closing(portal.db()) as c:
        assert c.execute('SELECT name FROM personal_agents WHERE id=?',(AGENT,)).fetchone()[0]=='Private agent'
        assert c.execute('SELECT name FROM personal_skills WHERE id=?',(SKILL,)).fetchone()[0]=='Private skill'
    print('PASS restricted actor cannot read or change another account’s private agent/skill')


if __name__=='__main__':
    if '--seed' in sys.argv:
        seed()
    elif '--rollback' in sys.argv:
        check_rollback()
    elif '--private' in sys.argv:
        check_private_resources()
    else:
        check()
