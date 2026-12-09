"""Persist a verified, private GoClaw tenant for an active Fada member."""
from dataclasses import dataclass
from urllib.error import HTTPError
from uuid import UUID

from access_policy import MEMBER, ROLES
from native_gateway import access, http, identity


MASTER_TENANT = UUID('0193a5b0-7000-7000-8000-000000000001')


class TenantProvisionError(RuntimeError):
    pass


@dataclass(frozen=True)
class PersonalTenant:
    gateway_user: str
    tenant_id: str
    slug: str


class TenantDirectory:
    def __init__(self, root, port):
        self.root = root
        self.port = port

    def request(self, path, body=None):
        return http(self.port, access(self.root), path, body)

    def find(self, slug):
        matches = [row for row in self.request('/v1/tenants')['tenants'] if row.get('slug') == slug]
        if len(matches) > 1:
            raise TenantProvisionError('Tenant slug is ambiguous')
        return matches[0] if matches else None

    def get_or_create(self, slug):
        existing = self.find(slug)
        if existing:
            return existing
        try:
            return self.request('/v1/tenants', {'name':slug, 'slug':slug})
        except (HTTPError, TimeoutError):
            # The pinned gateway can return 500 for an already committed slug.
            # Reconcile a concurrent create or a timed-out response by exact slug.
            existing = self.find(slug)
            if existing:
                return existing
            raise

    def ensure_member(self, scope, *, add_missing):
        path = f'/v1/tenants/{scope.tenant_id}/users'

        def member_exists():
            users = self.request(path)['users']
            if any(user.get('user_id') != scope.gateway_user or user.get('role') != 'operator' for user in users):
                raise TenantProvisionError('Personal tenant has unexpected membership')
            return bool(users)

        if not member_exists():
            if not add_missing:
                raise TenantProvisionError('Persisted personal tenant membership was revoked')
            try:
                self.request(path, {'user_id':scope.gateway_user, 'role':'operator'})
            except (HTTPError, TimeoutError):
                if not member_exists():
                    raise
            if not member_exists():
                raise TenantProvisionError('Gateway membership could not be verified')


def active_actor(c, email, roles):
    actor=c.execute("""SELECT role FROM people WHERE email=?
                       AND email NOT IN (SELECT email FROM locked_people)""",(email,)).fetchone()
    return actor is not None and actor['role'] in roles


def private_id(value):
    result = UUID(value)
    if result in (MASTER_TENANT,UUID(int=0)):
        raise TenantProvisionError('Personal tenant cannot use the master tenant')
    return str(result)


def validate(details, gateway_user, slug):
    tenant_id = private_id(details['id'])
    if details.get('slug') != slug or details.get('status') != 'active':
        raise TenantProvisionError('Personal tenant failed scope validation')
    return PersonalTenant(gateway_user,tenant_id,slug)


def provision(c, directory, email, *, roles=(MEMBER,)):
    """Run outside a caller transaction. Only store a verified native tenant."""
    if c.in_transaction or not active_actor(c,email,roles):
        raise TenantProvisionError('An active Fada member is required')
    user = identity(email)
    slug = 'personal-' + user
    existing = c.execute('SELECT * FROM personal_ai_tenants WHERE email=?',(email,)).fetchone()
    try:
        if existing:
            if existing['gateway_user'] != user or existing['slug'] != slug:
                raise TenantProvisionError('Stored personal tenant does not match member')
            identifier = private_id(existing['tenant_id'])
            details = directory.request('/v1/tenants/'+identifier)
        else:
            details = directory.get_or_create(slug)
        scope = validate(details,user,slug)
        if existing and scope.tenant_id != identifier:
            raise TenantProvisionError('Gateway returned a different tenant')
        directory.ensure_member(scope,add_missing=existing is None)
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise TenantProvisionError('Could not provision a private GoClaw tenant') from error
    with c:
        c.execute('BEGIN IMMEDIATE')
        if not active_actor(c,email,roles):
            raise TenantProvisionError('Fada member access changed during provisioning')
        c.execute('''INSERT INTO personal_ai_tenants(email,gateway_user,tenant_id,slug)
                     VALUES (?,?,?,?) ON CONFLICT(email) DO NOTHING''',
                  (email,scope.gateway_user,scope.tenant_id,scope.slug))
        saved = c.execute('SELECT gateway_user,tenant_id,slug FROM personal_ai_tenants WHERE email=?',(email,)).fetchone()
        if tuple(saved) != (scope.gateway_user,scope.tenant_id,scope.slug):
            raise TenantProvisionError('Concurrent personal tenant mapping does not match')
    return scope


def provision_actor(c,directory,email):
    return provision(c,directory,email,roles=ROLES)
