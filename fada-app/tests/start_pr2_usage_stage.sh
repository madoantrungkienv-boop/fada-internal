#!/usr/bin/env bash
set -Eeuo pipefail
umask 077
stage=$(realpath "$1")
candidate=$(realpath "$2")
[[ "$stage" == /opt/fada/native-staging.* && "$candidate" == "$stage"/pr2-usage.* ]]
cd "$candidate"
mkdir -m 700 fixture
grep '^FADA_GATEWAY_TOKEN=' "$stage/.env" > fixture/.env
export FADA_ROOT="$candidate/fixture" FADA_PORT=14636 FADA_GOCLAW_PORT=14631
export FADA_ORIGIN=http://localhost:14635 FADA_GOCLAW_URL=http://127.0.0.1:14631
python3 -B - <<'PY'
from contextlib import closing
from cryptography.fernet import Fernet
import json
import portal
from personal_agents import create

root=portal.ROOT
owner='owner-usage@p2.test'
lead='lead-usage@p2.test'
a,b=('member-a@p2.test','member-b@p2.test')
(root/'bootstrap-roles.json').write_text(json.dumps({'owners':[owner],'lead':lead,'admins':[a,b]}))
(root/'ai-encryption.key').write_bytes(Fernet.generate_key())
portal.initialize()
with closing(portal.db()) as c,c:
    for label,email,task in (('A',a,'a'*32),('B',b,'b'*32)):
        portal.account_password.set_password(c,email,'Fada-Staging-Usage-2026!')
        c.execute("""INSERT INTO jobs(id,title,brief,assignee,due,status,project_id)
                     VALUES (?,?,?,?, '2030-01-01T09:00','Đã giao',1)""",
                  (task,'Kiểm thử usage Member '+label,'Trả lời đúng một dòng: Fada staging '+label,email))
        c.commit()
        create(c,email,'Agent kiểm thử '+label,'Trả lời đúng một dòng theo brief.')
    c.execute('INSERT INTO project_managers VALUES (1,?)',(lead,))
PY
python3 -B deployment/native_nginx.py deployment/fada.nginx.conf nginx-base.conf "$candidate/ui" stage
sed -e 's/14632/14635/g' -e 's/14633/14636/g' -e 's/^pid nginx.pid;/pid nginx-pr2.pid;/' nginx-base.conf > nginx.conf
nohup python3 -B portal.py >portal.log 2>&1 </dev/null &
echo $! > portal.pid
nginx -p "$candidate" -c "$candidate/nginx.conf" -t
nginx -p "$candidate" -c "$candidate/nginx.conf"
curl --retry 8 --retry-all-errors --retry-delay 1 -fsS http://127.0.0.1:14635/health
echo
