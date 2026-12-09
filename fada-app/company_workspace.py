"""Server-side tenant and membership lookup for the Fada company runtime."""
from contextlib import contextmanager
import os
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request,build_opener
import json

from access_policy import ROLES
from native_gateway import access,identity
from personal_tenants import (
    PersonalTenant, TenantDirectory, TenantProvisionError, active_actor, private_id,
)
from scoped_gateway import NoRedirect,lease

PERSONAL='/v1/fada-runtime/personal'


def configured_tenant_id():
    value=os.environ.get('FADA_COMPANY_TENANT_ID','')
    if not value:
        path=Path(os.environ.get('FADA_ROOT','/opt/fada'))/'company-tenant-id'
        if path.is_file():
            value=path.read_text(encoding='ascii').strip()
    try:
        return private_id(value) if value else None
    except (ValueError,TypeError) as error:
        raise TenantProvisionError('Company tenant configuration is invalid') from error


def verified_scope(db,directory,email,configured):
    if not active_actor(db,email,ROLES):
        raise TenantProvisionError('An active Fada account is required')
    try:
        tenant_id=private_id(configured)
        verify_tenant(directory,tenant_id)
        actor=identity(email)
        memberships=directory.request(f'/v1/tenants/{tenant_id}/users')['users'] or []
        matches=[row for row in memberships if row.get('user_id')==actor]
        if len(matches)!=1 or matches[0].get('role')!='operator':
            raise TenantProvisionError('Company membership is unavailable')
        return PersonalTenant(actor,tenant_id,'fada')
    except (OSError,KeyError,ValueError,TypeError,AttributeError) as error:
        raise TenantProvisionError('Company runtime is unavailable') from error


def verify_tenant(directory,tenant_id):
    tenant=directory.request(f'/v1/tenants/{tenant_id}')
    if tenant.get('id')!=tenant_id or tenant.get('slug')!='fada' or tenant.get('status')!='active':
        raise TenantProvisionError('Company tenant has not been verified')


def enroll(db,directory,email,tenant_id):
    if not active_actor(db,email,ROLES):
        raise TenantProvisionError('An active Fada account is required')
    tenant_id=private_id(tenant_id)
    verify_tenant(directory,tenant_id)
    user=identity(email)
    path=f'/v1/tenants/{tenant_id}/users'
    users=directory.request(path)['users'] or []
    if not any(row.get('user_id')==user for row in users):
        try:
            directory.request(path,{'user_id':user,'role':'operator'})
        except (HTTPError,TimeoutError):
            pass
    return verified_scope(db,directory,email,tenant_id)


@contextmanager
def company_lease(db,root,port,email,*,authorize):
    def verify_session():
        person=authorize(db)
        if not person or person['email']!=email:
            raise TenantProvisionError('Fada session is unavailable')

    verify_session()
    scope=verified_scope(db,TenantDirectory(root,port),email,configured_tenant_id())
    verify_session()
    with lease(root,port,scope,name='fada-company-runtime') as call:
        verify_session()
        yield scope,call


def revoke_generation(root,port,tenant_id,email,generation):
    path=PERSONAL+'/revoke-owner'
    payload=json.dumps({'owner':identity(email),'generation':generation}).encode()
    request=Request(f'http://127.0.0.1:{port}'+path,data=payload,
                    headers={'Authorization':'Bearer '+access(root),'X-GoClaw-User-Id':'system',
                             'X-GoClaw-Tenant-Id':tenant_id,'Content-Type':'application/json'})
    try:
        with build_opener(NoRedirect()).open(request,timeout=5) as response:
            return json.load(response).get('revoked') is True
    except (HTTPError,OSError,ValueError):
        return False
