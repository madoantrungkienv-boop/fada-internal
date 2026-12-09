from contextlib import contextmanager
import hashlib
import logging
import os
from urllib.error import HTTPError
from uuid import UUID

from access_policy import ROLES, audit
from native_gateway import GatewayError, identity
from personal_tenants import PersonalTenant, active_actor, private_id
from scoped_gateway import lease
from company_workspace import configured_tenant_id,revoke_generation
from task_pipeline import StaleRun


def gateway_port():
    return int(os.environ.get('FADA_GOCLAW_PORT','14621'))


@contextmanager
def resource_lock(root,email):
    from fcntl import LOCK_EX,flock

    directory=root/'ai-resource-locks'
    directory.mkdir(mode=0o700,exist_ok=True)
    with (directory/identity(email)).open('ab') as stream:
        flock(stream,LOCK_EX)
        yield


def connection(c,email):
    return c.execute('SELECT * FROM ai_connections WHERE email=?',(email,)).fetchone()


def audit_connection(c,actor,email,event,before,after):
    def provider(row):
        if row and row['provider'] in ('openai','openrouter'):
            return row['provider']
        return 'connected' if row else ''
    audit(c,actor,email,event,provider(before),provider(after))


def check_connection(c,email,expected):
    current=connection(c,email)
    if not active_actor(c,email,ROLES) or not current or tuple(current)!=tuple(expected):
        raise StaleRun()


def provider_name(email,credential):
    return 'fada-private-'+hashlib.sha256(email.encode()+b'\0'+credential).hexdigest()[:32]


def bind_resource(c,email,scope,provider,expected):
    with c:
        c.execute('BEGIN IMMEDIATE')
        check_connection(c,email,expected)
        c.execute('''INSERT INTO personal_ai_resources(email,tenant_id,provider) VALUES (?,?,?)
                     ON CONFLICT(email,provider) DO NOTHING''',
                  (email,scope.tenant_id,provider))
        row=c.execute('SELECT tenant_id,retired FROM personal_ai_resources WHERE email=? AND provider=?',(email,provider)).fetchone()
        if row['tenant_id']!=scope.tenant_id or row['retired']:
            raise StaleRun()


def retire(c,email):
    c.execute('UPDATE personal_ai_resources SET retired=1 WHERE email=? AND retired=0',(email,))


def epoch(c,email):
    row=c.execute('SELECT epoch FROM personal_ai_credential_epochs WHERE email=?',(email,)).fetchone()
    return row[0] if row else 0


def bump(c,email):
    c.execute('''INSERT INTO personal_ai_credential_epochs VALUES (?,1)
                 ON CONFLICT(email) DO UPDATE SET epoch=personal_ai_credential_epochs.epoch+1''',(email,))


def rotate(c,email):
    tenant=configured_tenant_id()
    if tenant:
        c.execute('''INSERT INTO company_provider_revocations VALUES (?,?,?)
                     ON CONFLICT(tenant_id,email) DO UPDATE SET generation=excluded.generation
                     WHERE company_provider_revocations.generation < excluded.generation''',
                  (tenant,email,epoch(c,email)+1))
    bump(c,email)
    retire(c,email)


def cleanup_company(c,root,*,email=None):
    sql='SELECT * FROM company_provider_revocations'
    rows=c.execute(sql+(' WHERE email=?' if email else '')+' ORDER BY tenant_id,email LIMIT 24',
                   (email,) if email else ()).fetchall()
    for row in rows:
        if not revoke_generation(root,gateway_port(),row['tenant_id'],row['email'],row['generation']):
            continue
        with c:
            c.execute('DELETE FROM company_provider_revocations WHERE tenant_id=? AND email=? AND generation=?',
                      (row['tenant_id'],row['email'],row['generation']))
    return all(not c.execute('SELECT 1 FROM company_provider_revocations WHERE tenant_id=? AND email=?',
                             (row['tenant_id'],row['email'])).fetchone() for row in rows)


def disconnect(c,email,*,actor=None):
    before=connection(c,email)
    rotate(c,email)
    c.execute('DELETE FROM ai_connections WHERE email=?',(email,))
    c.execute('DELETE FROM ai_login_states WHERE email=?',(email,))
    if actor and before:
        audit_connection(c,actor,email,'ai.disconnect',before,None)


def cleanup(c,root,*,email=None):
    """Retry without dropping pending work on a gateway error."""
    cleanup_company(c,root,email=email)
    sql='SELECT * FROM personal_ai_resources WHERE retired=1'
    rows=c.execute(sql+(' AND email=?' if email else '')+' ORDER BY email,provider LIMIT 24',(email,) if email else ()).fetchall()
    for row in rows:
        try:
            with resource_lock(root,row['email']):
                scope_row=c.execute('SELECT tenant_id,slug FROM personal_ai_tenants WHERE email=?',(row['email'],)).fetchone()
                if not scope_row or scope_row['tenant_id']!=row['tenant_id']:
                    continue
                scope=PersonalTenant(identity(row['email']),private_id(row['tenant_id']),scope_row['slug'])
                with lease(root,gateway_port(),scope,admin=True) as call:
                    providers=call('/v1/providers')['providers'] or []
                    for provider in providers:
                        if provider.get('name')==row['provider']:
                            try:
                                call('/v1/providers/'+str(UUID(provider['id'])),{'enabled':False},method='PUT')
                            except HTTPError as error:
                                if error.code!=404:
                                    raise
                # Keep the retired binding as a tombstone against accidental reuse.
                c.execute('UPDATE personal_ai_resources SET retired=2 WHERE email=? AND provider=? AND retired=1',
                          (row['email'],row['provider']))
                c.commit()
        except (OSError,GatewayError,ValueError,KeyError,TypeError):
            c.rollback()
            logging.warning('Personal gateway resource cleanup will be retried')
