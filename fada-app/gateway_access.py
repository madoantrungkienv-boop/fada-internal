"""Fada-session gate for the selected administration APIs on the private gateway."""
from contextlib import closing
import hmac
import json
import os
import re
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from access_policy import is_owner
from native_gateway import GatewayError, access, master
from company_workspace import configured_tenant_id


UUID = r'[0-9a-fA-F-]{36}'
ROOTS = r'(?:agents|providers|skills|channels/instances)'
HTTP_ROUTES = {
    'GET': (rf'/v1/{ROOTS}(?:/{UUID})?', rf'/v1/providers/{UUID}/models',
            rf'/v1/skills/{UUID}/(?:versions|grants/agent)'),
    'POST': (rf'/v1/{ROOTS}', r'/v1/skills/upload',
             rf'/v1/skills/{UUID}/grants/agent', rf'/v1/providers/{UUID}/verify'),
    'PUT': (rf'/v1/{ROOTS}/{UUID}',),
    'PATCH': (rf'/v1/{ROOTS}/{UUID}',),
    'DELETE': (rf'/v1/{ROOTS}/{UUID}', rf'/v1/skills/{UUID}/grants/agent/{UUID}'),
}
OWNER_RPC = {
    'status','agents.list','agents.files.list','agents.files.get','agents.files.set',
    'skills.list','skills.get','skills.update',
    'channels.list','channels.status','channels.toggle',
    'cron.list','cron.status',
}
MAX_BODY = 4 * 1024 * 1024


class Denied(Exception):
    pass


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def owner_call(root,person,method,args):
    if not is_owner(person) or method not in OWNER_RPC:
        raise Denied()
    tenant=configured_tenant_id()
    with master(root,int(os.environ.get('FADA_GOCLAW_PORT','14621')),tenant) as gateway:
        # The browser cannot select a different tenant, even with an Owner session.
        cleaned={key:value for key,value in args.items() if key not in ('tenant_id','tenantId','user_id','userId')}
        result=gateway.call(method,cleaned)
    if access(root) in json.dumps(result):
        raise Denied()
    return result


def http(handler,person,root,origin,db):
    path=urlsplit(handler.path)
    method=handler.command
    if not person:
        return handler.send(401)
    if not is_owner(person):
        if method=='GET' and not path.query and path.path in ('/v1/agents','/v1/providers'):
            return handler.send(200,json.dumps({path.path.rsplit('/',1)[1]:[]}),content_type='application/json')
        return handler.send(403)
    if not any(re.fullmatch(route,path.path) for route in HTTP_ROUTES.get(method,())):
        return handler.send(403)
    if method!='GET' and not hmac.compare_digest(handler.headers.get('Origin',''),origin):
        return handler.send(403)
    try:
        size=int(handler.headers.get('Content-Length','0'))
        if not 0<=size<=MAX_BODY or handler.headers.get('Transfer-Encoding'):
            return handler.send(413)
        body=handler.rfile.read(size) if size else None
        if size and len(body)!=size:
            return handler.send(400)
        with closing(db()) as c:
            if not is_owner(handler.person(c)):
                return handler.send(403)
        secret=access(root)
        # Scope is fixed by this route. Browser auth, user, tenant, and query are never forwarded.
        headers={'Authorization':'Bearer '+secret,'X-GoClaw-User-Id':'system',
                 'Content-Type':handler.headers.get('Content-Type','application/json')}
        tenant=configured_tenant_id()
        if tenant:
            headers['X-GoClaw-Tenant-Id']=tenant
            if body and headers['Content-Type'].split(';',1)[0]=='application/json':
                fields=json.loads(body)
                if not isinstance(fields,dict):
                    return handler.send(400)
                for key in ('tenant_id','tenantId','owner_user_id','fada_generation'):
                    fields.pop(key,None)
                body=json.dumps(fields).encode()
        request=Request(f"http://127.0.0.1:{int(os.environ.get('FADA_GOCLAW_PORT','14621'))}"+path.path,
                        data=body,method=method,headers=headers)
        try:
            response=build_opener(NoRedirect()).open(request,timeout=12)
        except HTTPError as error:
            response=error
        with closing(response):
            payload=response.read(MAX_BODY+1)
            status=response.code
        with closing(db()) as c:
            if not is_owner(handler.person(c)):
                return handler.send(403)
        if len(payload)>MAX_BODY or secret.encode() in payload or 300<=status<400:
            return handler.send(502)
        if payload:
            json.loads(payload)
        return handler.send(status,payload,content_type='application/json')
    except (OSError,ValueError,GatewayError):
        return handler.send(502)
