"""Server-side tenant and membership lookup for the Fada company runtime."""
from contextlib import contextmanager
import os

from access_policy import ROLES
from native_gateway import identity
from personal_tenants import (
    PersonalTenant, TenantDirectory, TenantProvisionError, active_actor, private_id,
)
from scoped_gateway import lease


def configured_tenant_id():
    value=os.environ.get('FADA_COMPANY_TENANT_ID','')
    try:
        return private_id(value) if value else None
    except (ValueError,TypeError) as error:
        raise TenantProvisionError('Company tenant configuration is invalid') from error


def verified_scope(db,directory,email,configured):
    if not active_actor(db,email,ROLES):
        raise TenantProvisionError('An active Fada account is required')
    try:
        tenant_id=private_id(configured)
        tenant=directory.request(f'/v1/tenants/{tenant_id}')
        if (tenant.get('id')!=tenant_id or tenant.get('slug')!='fada' or
                tenant.get('status')!='active'):
            raise TenantProvisionError('Company tenant has not been verified')
        actor=identity(email)
        memberships=directory.request(f'/v1/tenants/{tenant_id}/users')['users'] or []
        matches=[row for row in memberships if row.get('user_id')==actor]
        if len(matches)!=1 or matches[0].get('role')!='operator':
            raise TenantProvisionError('Company membership is unavailable')
        return PersonalTenant(actor,tenant_id,'fada')
    except (OSError,KeyError,ValueError,TypeError,AttributeError) as error:
        raise TenantProvisionError('Company runtime is unavailable') from error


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
