"""Short-lived, tenant-bound API capability. Never exported to a browser."""
from contextlib import contextmanager
import json
import logging
from urllib.request import HTTPRedirectHandler, Request, build_opener
from uuid import UUID

from native_gateway import GatewayError, access, master
from personal_tenants import private_id


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def client(port,scope,token):
    tenant_id=private_id(scope.tenant_id)
    opener=build_opener(NoRedirect())

    def call(path,body=None,*,method=None,content_type='application/json'):
        if not path.startswith('/v1/') or path.startswith('/v1/api-keys') or path.startswith('/v1/tenants'):
            raise GatewayError('Invalid personal gateway route')
        data=body if isinstance(body,bytes) or body is None else json.dumps(body).encode()
        request=Request(f'http://127.0.0.1:{port}'+path,data=data,method=method,
                        headers={'Authorization':'Bearer '+token,'X-GoClaw-User-Id':scope.gateway_user,
                                 'X-GoClaw-Tenant-Id':tenant_id,'Content-Type':content_type})
        with opener.open(request,timeout=60) as response:
            result=response.read()
            return json.loads(result) if result else {}
    return call


@contextmanager
def lease(root,port,scope,*,admin=False,name='fada-private-runtime'):
    tenant_id=private_id(scope.tenant_id)
    permission='operator.admin' if admin else 'operator.write'
    with master(root,port) as gateway:
        issued=gateway.call('api_keys.create',{'name':name,
                            'scopes':[permission],'owner_id':scope.gateway_user,
                            'tenant_id':tenant_id,'expires_in':120})
    key_id=str(UUID(issued['id']))
    try:
        yield client(port,scope,issued['key'])
    finally:
        try:
            request=Request(f'http://127.0.0.1:{port}/v1/api-keys/{key_id}/revoke',data=b'{}',
                            headers={'Authorization':'Bearer '+access(root),'X-GoClaw-User-Id':'system',
                                     'X-GoClaw-Tenant-Id':tenant_id,'Content-Type':'application/json'})
            with build_opener(NoRedirect()).open(request,timeout=12) as response:
                response.read()
        except (OSError,GatewayError):
            # The scoped key remains server-only and expires independently.
            logging.warning('Personal runtime lease cleanup pending expiry')
