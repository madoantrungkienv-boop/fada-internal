"""Report legacy Fada providers in the master tenant. Apply only during an approved cutover."""
import argparse
import hashlib
import re
import sqlite3
import sys
from pathlib import Path
from uuid import UUID

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from native_gateway import access
from personal_tenants import MASTER_TENANT
from scoped_gateway import NoRedirect
from urllib.request import Request,build_opener
import json


LEGACY_PROVIDER=re.compile(r'fada-[0-9a-f]{24}')
LEGACY_AGENT=re.compile(r'(?:own-[0-9a-f]{26}|[0-9a-f]{25}|caption|visual|review)')


def matching(resources,agents,people):
    verified=[]
    unclear=[]
    for provider in resources:
        name=provider.get('name','')
        if (not LEGACY_PROVIDER.fullmatch(name) or provider.get('tenant_id')!=str(MASTER_TENANT)
                or provider.get('provider_type') not in ('openai','openai_compat') or not provider.get('enabled')):
            continue
        consumers=[agent for agent in agents if agent.get('provider')==name]
        if consumers and all(
                a.get('tenant_id')==str(MASTER_TENANT) and a.get('owner_id') in people
                and a.get('agent_key','').startswith(name+'-')
                and LEGACY_AGENT.fullmatch(a['agent_key'][len(name)+1:])
                for a in consumers):
            verified.append(provider)
        else:
            unclear.append(provider)
    return verified,unclear


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--root',required=True,type=Path)
    parser.add_argument('--port',required=True,type=int)
    parser.add_argument('--apply',action='store_true')
    args=parser.parse_args()
    root=args.root.resolve()
    token=access(root)
    opener=build_opener(NoRedirect())

    def request(path, data=None):
        request=Request(f'http://127.0.0.1:{args.port}'+path,method='PUT' if data else 'GET',
                        data=json.dumps(data).encode() if data else None,
                        headers={'Authorization':'Bearer '+token,'X-GoClaw-User-Id':'system',
                                 'X-GoClaw-Tenant-Id':str(MASTER_TENANT),'Content-Type':'application/json'})
        with opener.open(request,timeout=15) as response:
            payload=response.read()
            return json.loads(payload) if payload else {}

    with sqlite3.connect(f'file:{root}/portal.sqlite3?mode=ro',uri=True) as db:
        people={'fada-'+hashlib.sha256(email.encode()).hexdigest()[:24] for email, in db.execute('SELECT email FROM people')}
    providers=request('/v1/providers')['providers']
    agents=request('/v1/agents')['agents']
    verified,unclear=matching(providers,agents,people)
    print(f'Verified enabled legacy providers: {len(verified)}. Require manual review: {len(unclear)}.')
    if args.apply:
        for provider in verified:
            request('/v1/providers/'+str(UUID(provider['id'])),{'enabled':False})
        remaining,unclear=matching(request('/v1/providers')['providers'],agents,people)
        if remaining or unclear:
            raise SystemExit('Legacy providers still require review')
        print('Verified legacy providers are disabled')


if __name__=='__main__':
    main()
