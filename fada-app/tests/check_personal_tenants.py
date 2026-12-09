"""Staging-only contract test. Does not invoke any model provider."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
import os
from pathlib import Path
import secrets
import sys
from tempfile import TemporaryDirectory
from urllib.error import HTTPError
from urllib.request import Request, urlopen

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import portal
from native_gateway import access, identity
from personal_tenants import MASTER_TENANT, TenantDirectory, TenantProvisionError, provision


PORT=14631
tag=secrets.token_hex(6)
member_a,member_b,lead,owner=(f'{role}-{tag}@p2.test' for role in ('a','b','lead','owner'))


def attempt_cross_tenant(root, member, tenant):
    request=Request(f'http://127.0.0.1:{PORT}/v1/agents',headers={
        'Authorization':'Bearer '+access(root),
        'X-GoClaw-User-Id':identity(member),
        'X-GoClaw-Tenant-Id':tenant,
    })
    try:
        with urlopen(request,timeout=15):
            raise AssertionError('A member gained access to another private tenant')
    except HTTPError as error:
        assert error.code in (401,403),error.code


if __name__=='__main__':
    staging_source=Path(sys.argv[1]).resolve()
    assert staging_source.parent==Path('/opt/fada') and staging_source.name.startswith('native-staging.')
    with TemporaryDirectory() as directory:
        root=Path(directory)
        portal.ROOT=root
        (root/'.env').write_text('FADA_GATEWAY_TOKEN='+access(staging_source)+'\n')
        os.chmod(root/'.env',0o600)
        (root/'bootstrap-roles.json').write_text(json.dumps({
            'lead':lead,'admins':[member_a,member_b],'owners':[owner],
        }))
        portal.initialize()
        portal.initialize()
        gateway=TenantDirectory(root,PORT)

        def provision_for(email):
            with closing(portal.db()) as c:
                return provision(c,gateway,email)

        with ThreadPoolExecutor(max_workers=2) as pool:
            first,second=pool.map(provision_for,[member_a,member_a])
        assert first==second and gateway.find(first.slug)['id']==first.tenant_id
        assert sum(row['slug']==first.slug for row in gateway.request('/v1/tenants')['tenants'])==1
        print('PASS concurrent provisioning: one native tenant and one Portal mapping')

        # Simulated crash after gateway tenant creation and before membership or local commit.
        partial=gateway.get_or_create('personal-'+identity(member_b))
        second_scope=provision_for(member_b)
        assert second_scope.tenant_id==partial['id'] and second_scope.tenant_id!=first.tenant_id
        assert provision_for(member_b)==second_scope
        attempt_cross_tenant(root,member_a,second_scope.tenant_id)
        attempt_cross_tenant(root,member_b,first.tenant_id)
        print('PASS recovery after partial create and cross-tenant denial in both directions')

        revoke=Request(f'http://127.0.0.1:{PORT}/v1/tenants/{first.tenant_id}/users/{first.gateway_user}',
                       method='DELETE',headers={'Authorization':'Bearer '+access(root),'X-GoClaw-User-Id':'system'})
        with urlopen(revoke,timeout=15):
            pass
        try:
            provision_for(member_a)
        except TenantProvisionError:
            assert not gateway.request(f'/v1/tenants/{first.tenant_id}/users')['users']
        else:
            raise AssertionError('Provisioning recreated revoked membership')
        print('PASS retry does not restore a revoked membership for an existing mapping')

        with closing(portal.db()) as c,c:
            assert c.execute('SELECT count(*) FROM personal_ai_tenants').fetchone()[0]==2
            c.execute('UPDATE personal_ai_tenants SET tenant_id=? WHERE email=?',(str(MASTER_TENANT),member_a))
            c.execute('INSERT INTO locked_people VALUES (?)',(member_b,))
        for email in (member_a,member_b,lead):
            try:
                provision_for(email)
            except TenantProvisionError:
                continue
            raise AssertionError('Provisioning did not fail closed')
        print('PASS fail-closed: corrupt mapping, locked member, non-member')
