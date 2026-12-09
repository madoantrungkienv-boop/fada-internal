"""Verify the published Fada site with an isolated, single-use account."""
from contextlib import closing
from http.client import HTTPSConnection
import json
import os
import re
import secrets
from urllib.parse import urlencode, urlsplit
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import portal
from company_workspace import configured_tenant_id,enroll
from native_gateway import access,identity
from personal_tenants import TenantDirectory


base = 'https://fada.mkstudio.io.vn'
assert portal.ORIGIN == base and str(portal.ROOT) == '/opt/fada'


def request(path, *, cookie='', fields=None, status=200, host='fada.mkstudio.io.vn'):
    headers = {'Cookie': cookie} if cookie else {}
    body = None
    if fields is not None:
        headers.update({'Origin':base, 'Content-Type':'application/x-www-form-urlencoded'})
        body = urlencode(fields)
    with closing(HTTPSConnection(host, timeout=12)) as connection:
        connection.request('POST' if fields is not None else 'GET', path, body, headers)
        response = connection.getresponse()
        result = response.read()
        assert response.status == status, (path, response.status)
        return result, response.headers


request('/health')
assert b'/join/forgot-password' in request('/join')[0]
request('/work',status=302)
request('/v1/fada/board',status=401)

address = f'fada-release-{secrets.token_hex(8)}@example.invalid'
role = os.environ.get('FADA_SMOKE_ROLE', 'member')
assert role in ('lead', 'member')
tenant=configured_tenant_id()
native=portal.goclaw_work.enabled()
port=portal.ai_lifecycle.gateway_port()
with closing(portal.db()) as conn, conn:
    conn.execute('INSERT INTO people (email,role) VALUES (?,?)',(address,role))
    old_task = conn.execute('SELECT id,project_id FROM jobs ORDER BY id LIMIT 1').fetchone() if role == 'lead' else None
    if old_task:
        conn.execute('INSERT INTO project_managers VALUES (?,?)', (old_task['project_id'],address))
try:
    if native:
        with closing(portal.db()) as conn:
            enroll(conn,TenantDirectory(portal.ROOT,port),address,tenant)
    code = urlsplit(portal.invite(address)).fragment
    _, headers = request('/join',fields={'key':code},status=303)
    assert headers['Location'] == '/'
    setting = headers['Set-Cookie']
    assert '; Secure;' in setting and '; HttpOnly;' in setting
    cookie = setting.split(';',1)[0]
    assert request('/',cookie=cookie,status=303)[1]['Location'] == '/work'
    work = request('/work',cookie=cookie)[0]
    asset = re.search(rb'/fada-ui/assets/index-[\w-]+\.js',work)
    assert asset
    request(asset.group().decode())
    session = json.loads(request('/v1/fada/session',cookie=cookie)[0])
    board = json.loads(request('/v1/fada/board',cookie=cookie)[0])
    assert session['email']==address and session['role']==role
    if old_task:
        task_id=old_task['id']
        assert any(task['id']==task_id for task in board['tasks'])
        _, legacy=request('/job/'+task_id,cookie=cookie,status=303)
        assert legacy['Location']=='/work/tasks/'+task_id
        request(legacy['Location'],cookie=cookie)
        task=json.loads(request('/v1/fada/job/'+task_id,cookie=cookie)[0])
        assert task['id']==task_id and task['managed']
    else:
        assert not board['tasks'] and not board['projects']
    if native:
        assert session['nativeWork']
        for category in ('agents','skills'):
            assert isinstance(json.loads(request('/v1/fada/work/'+category,cookie=cookie)[0])['items'],list)
    if tenant:
        assert session['companyWorkspace'] and session['gatewayTenant']==tenant
        chat=json.loads(request('/v1/fada/chat',cookie=cookie)[0])
        assert not chat['threads'] and not chat['connected']
        assert not json.loads(request('/v1/fada/memory',cookie=cookie)[0])['items']
        projects=json.loads(request('/v1/fada/teams',cookie=cookie)[0])['projects']
        assert bool(projects)==bool(old_task)
        request('/v1/fada/vault',cookie=cookie)
    request('/goclaw/access',cookie=cookie,status=410)
    request('/v1/fada/team',cookie=cookie,status=403)
    if role == 'lead':
        request('/v1/fada/report',cookie=cookie)
finally:
    with closing(portal.db()) as conn, conn:
        for table in ('sessions','invites','project_managers','people'):
            conn.execute(f'DELETE FROM {table} WHERE email=?',(address,))
    if native:
        remove=Request(f'http://127.0.0.1:{port}/v1/tenants/{tenant}/users/{identity(address)}',method='DELETE',
                       headers={'Authorization':'Bearer '+access(portal.ROOT),'X-GoClaw-User-Id':'system'})
        try:
            with urlopen(remove,timeout=8) as response:
                response.read()
        except HTTPError as error:
            if error.code!=404:
                raise
print(f'PASS production Fada health, {role} one-time login, protected task board and server-only gateway access')
if old_task:
    print('PASS existing task on the legacy public URL, work board and Teams')
