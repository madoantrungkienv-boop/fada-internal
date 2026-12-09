"""Prepare the company tenant and enroll existing active Fada accounts."""
from contextlib import closing
from pathlib import Path
import argparse
import os
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import portal
from ai_lifecycle import gateway_port
from company_workspace import enroll
from install_manager import install
from personal_tenants import TenantDirectory,private_id


def prepare():
    directory=TenantDirectory(portal.ROOT,gateway_port())
    tenant=directory.get_or_create('fada')
    identifier=private_id(tenant['id'])
    if tenant.get('slug')!='fada' or tenant.get('status')!='active':
        raise SystemExit('The Fada tenant is not active')
    with closing(portal.db()) as db:
        accounts=[row['email'] for row in db.execute("""SELECT email FROM people WHERE role IN ('owner','lead','member')
                                      AND email NOT IN (SELECT email FROM locked_people) ORDER BY email""")]
        for email in accounts:
            enroll(db,directory,email,identifier)
    print(f'Enrolled {len(accounts)} active Fada accounts.')
    return identifier


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--write-config',action='store_true')
    parser.add_argument('--manager',action='store_true')
    args=parser.parse_args()
    identifier=prepare()
    if args.manager:
        install(portal.ROOT,gateway_port(),identifier)
    if args.write_config:
        target=portal.ROOT/'company-tenant-id'
        if target.exists() and target.read_text().strip()!=identifier:
            raise SystemExit('The configured company tenant does not match the prepared tenant')
        temporary=target.with_suffix('.new')
        temporary.write_text(identifier+'\n',encoding='ascii')
        os.chmod(temporary,0o600)
        temporary.replace(target)
