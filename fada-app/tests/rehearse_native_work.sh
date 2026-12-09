#!/usr/bin/env bash
set -Eeuo pipefail
umask 077
candidate=$(realpath "$1")
[[ "$candidate" == /opt/fada/native-staging.*/work-writer.* && -x "$candidate/goclaw-native" ]]
cd /opt/fada
db=$(<"$candidate/container")
[[ "$db" =~ ^fada-work-writer-[a-z0-9]+$ ]]
live=$(sudo -n docker compose ps -q goclaw)
image=$(sudo -n docker inspect --format '{{.Image}}' "$live")
runtime=$(mktemp -d "$candidate/native-runtime.XXXXXXXX")
mkdir "$runtime/fixture"
name="$db-native"
tenant=$(<company-tenant-id)
sudo -n docker exec "$db" psql -XqAt -v ON_ERROR_STOP=1 -U postgres -d work_fixture \
    -c 'UPDATE channel_instances SET enabled=false; UPDATE cron_jobs SET enabled=false;'
python3 -B - "$candidate" "$runtime" <<'PY'
from pathlib import Path
import secrets
import sys
root, runtime = map(Path,sys.argv[1:])
password = (root/'postgres.env').read_text().strip().split('=',1)[1]
token = secrets.token_hex(32)
(runtime/'fixture'/'.env').write_text('FADA_GATEWAY_TOKEN='+token+'\n')
(runtime/'environment').write_text('\n'.join((
    'GOCLAW_GATEWAY_TOKEN='+token, 'GOCLAW_ENCRYPTION_KEY='+secrets.token_hex(32),
    f'GOCLAW_POSTGRES_DSN=postgres://postgres:{password}@postgres:5432/work_fixture?sslmode=disable',
    'GOCLAW_FADA_PERSONAL_ENABLED=1','GOCLAW_HOST=0.0.0.0','GOCLAW_PORT=18790',
    'GOCLAW_CONFIG=/app/data/config.json','HTTP_PROXY=http://127.0.0.1:1',
    'HTTPS_PROXY=http://127.0.0.1:1','NO_PROXY=127.0.0.1,localhost,postgres','')))
PY
id=$(sudo -n docker run -d --name "$name" --link "$db:postgres" --publish 127.0.0.1::18790 \
    --env-file "$runtime/environment" \
    --mount "type=bind,src=$candidate/goclaw-native,dst=/app/goclaw,readonly" \
    --mount "type=bind,src=$candidate/000101_fada_personal_providers.up.sql,dst=/app/migrations/000101_fada_personal_providers.up.sql,readonly" \
    --mount "type=bind,src=$candidate/000101_fada_personal_providers.down.sql,dst=/app/migrations/000101_fada_personal_providers.down.sql,readonly" \
    "$image")
cleanup() {
    sudo -n docker logs "$id" > "$runtime/gateway.log" 2>&1 || true
    sudo -n docker rm -f "$id" >/dev/null
}
trap cleanup EXIT
port=$(sudo -n docker port "$id" 18790/tcp | cut -d: -f2)
curl -fsS --retry 10 --retry-all-errors --retry-delay 1 "http://127.0.0.1:$port/health" >/dev/null
src="$candidate/native-trial"
FADA_NATIVE_WORK=1 FADA_COMPANY_TENANT_ID="$tenant" FADA_ROOT="$runtime/fixture" FADA_GOCLAW_PORT="$port" \
    python3 -B "$src/tests/check_native_work_gateway.py"
