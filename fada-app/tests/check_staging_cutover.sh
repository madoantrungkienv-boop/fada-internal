#!/usr/bin/env bash
set -Eeuo pipefail
umask 077
candidate=$(realpath "$1")
[[ "$candidate" == /opt/fada/native-staging.*/pr3-ops.* && -f "$candidate/nginx-workflow.pid" ]]
cd "$candidate"
drill=$(mktemp -d "$candidate/portal-restore.XXXXXXXX")
cp nginx.conf "$drill/previous-nginx.conf"
cp fixture/{.env,bootstrap-roles.json} "$drill"
if [[ -f fixture/ai-encryption.key ]]; then cp fixture/ai-encryption.key "$drill"; fi
python3 - "$drill" <<'PY'
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

archive=Path(sys.argv[1])/'portal.sqlite3'
with closing(sqlite3.connect('file:fixture/portal.sqlite3?mode=ro',uri=True)) as source, closing(sqlite3.connect(archive)) as clone:
    source.backup(clone)
    assert clone.execute('PRAGMA integrity_check').fetchone()[0]=='ok'
    assert clone.execute('SELECT count(*) FROM jobs').fetchone()==source.execute('SELECT count(*) FROM jobs').fetchone()
    assert clone.execute('SELECT count(*) FROM native_reminder_events').fetchone()==source.execute('SELECT count(*) FROM native_reminder_events').fetchone()
    clone.execute("INSERT INTO projects (name) VALUES ('Fada Restore Drill Fixture')")
    clone.commit()
PY
export FADA_ROOT="$drill" FADA_PORT=14644 FADA_GOCLAW_PORT=14631
export FADA_ORIGIN=http://localhost:14642 FADA_GOCLAW_URL=http://127.0.0.1:14631
python3 -B portal.py >"$drill/portal.log" 2>&1 </dev/null &
restored_pid=$!
rollback() {
    cp "$drill/previous-nginx.conf" nginx.conf
    nginx -p "$candidate" -c "$candidate/nginx.conf" -t
    nginx -p "$candidate" -c "$candidate/nginx.conf" -s reload
}
cleanup() {
    result=$?
    trap - EXIT
    rollback || result=1
    kill "$restored_pid" 2>/dev/null || true
    wait "$restored_pid" 2>/dev/null || true
    exit "$result"
}
trap cleanup EXIT
curl --retry 5 --retry-all-errors --retry-delay 1 -fsS http://127.0.0.1:14644/health | grep -qx ok

probe() {
    python3 -B - "$1" <<'PY'
import sys
import time
from contextlib import closing
from http.client import HTTPConnection
from urllib.parse import urlencode

origin='http://localhost:14642'
login=urlencode({'action':'password','email':'owner@p0.test','password':'Isolated RBAC fixture 2026!'})
for attempt in range(12):
    with closing(HTTPConnection('127.0.0.1',14642,timeout=4)) as client:
        client.request('POST','/join',login,{'Origin':origin,'Content-Type':'application/x-www-form-urlencoded'})
        response=client.getresponse()
        assert response.status==303, response.status
        cookie=response.getheader('Set-Cookie').split(';')[0]
        response.read()
        client.request('GET','/v1/fada/projects',headers={'Cookie':cookie})
        response=client.getresponse()
        assert response.status==200, response.status
        found=b'Fada Restore Drill Fixture' in response.read()
        if found==(sys.argv[1]=='restored'):
            print('PASS login and project data:',sys.argv[1])
            break
    time.sleep(0.5)
else:
    raise SystemExit('Nginx did not switch Portal data')
PY
}
probe original
sed 's/127\.0\.0\.1:14643/127.0.0.1:14644/g' "$drill/previous-nginx.conf" > nginx.conf
nginx -p "$candidate" -c "$candidate/nginx.conf" -t
nginx -p "$candidate" -c "$candidate/nginx.conf" -s reload
probe restored
rollback
probe rolled-back
