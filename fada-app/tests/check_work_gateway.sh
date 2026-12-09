#!/usr/bin/env bash
set -Eeuo pipefail
umask 077
candidate=$(realpath "$1")
[[ "$candidate" == /opt/fada/native-staging.*/work-writer.* && -x "$candidate/goclaw-work" ]]
cd /opt/fada
db=$(<"$candidate/container")
[[ "$db" =~ ^fada-work-writer-[a-z0-9]+$ ]]
production_goclaw=$(sudo -n docker compose ps -q goclaw)
image=$(sudo -n docker inspect --format '{{.Image}}' "$production_goclaw")
name="$db-gateway"
runtime=$(mktemp -d "$candidate/gateway.XXXXXXXX")

query() {
    sudo -n docker exec "$db" psql -XqAt -v ON_ERROR_STOP=1 -U postgres -d work_fixture -c "$1"
}
query 'UPDATE channel_instances SET enabled=false; UPDATE cron_jobs SET enabled=false;'
statement="SELECT id,status,md5(metadata::text) FROM team_tasks WHERE metadata ? 'fada_work' ORDER BY id"
query "$statement" > "$runtime/tasks.before"
test -s "$runtime/tasks.before"
python3 -B - "$candidate" "$runtime" <<'PY'
from pathlib import Path
import secrets
import sys
root, runtime = map(Path,sys.argv[1:])
password = (root/'postgres.env').read_text().strip().split('=',1)[1]
token = secrets.token_hex(32)
key = secrets.token_hex(32)
(runtime/'environment').write_text('\n'.join((
    'GOCLAW_GATEWAY_TOKEN='+token, 'GOCLAW_ENCRYPTION_KEY='+key,
    f'GOCLAW_POSTGRES_DSN=postgres://postgres:{password}@127.0.0.1:5432/work_fixture?sslmode=disable',
    'GOCLAW_FADA_PERSONAL_ENABLED=1','GOCLAW_HOST=0.0.0.0','GOCLAW_PORT=18790',
    'GOCLAW_CONFIG=/app/data/config.json','HTTP_PROXY=http://127.0.0.1:1',
    'HTTPS_PROXY=http://127.0.0.1:1','NO_PROXY=127.0.0.1,localhost', '')))
PY
id=$(sudo -n docker run -d --name "$name" --network "container:$db" --env-file "$runtime/environment" \
    --mount "type=bind,src=$candidate/goclaw-work,dst=/app/goclaw,readonly" \
    --mount "type=bind,src=$candidate/000101_fada_personal_providers.up.sql,dst=/app/migrations/000101_fada_personal_providers.up.sql,readonly" \
    --mount "type=bind,src=$candidate/000101_fada_personal_providers.down.sql,dst=/app/migrations/000101_fada_personal_providers.down.sql,readonly" \
    "$image")
cleanup() {
    sudo -n docker logs "$id" > "$runtime/gateway.log" 2>&1 || true
    sudo -n docker rm -f "$id" >/dev/null
}
trap cleanup EXIT
ip=$(sudo -n docker inspect --format '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}' "$db")
curl -fsS --retry 10 --retry-all-errors --retry-delay 1 "http://$ip:18790/health" >/dev/null
query "$statement" > "$runtime/tasks.after"
cmp "$runtime/tasks.before" "$runtime/tasks.after"
printf 'PASS isolated GoClaw starts without changing Fada task state\n'
