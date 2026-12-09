#!/usr/bin/env bash
set -Eeuo pipefail
umask 077
stage=$(realpath "$1")
snapshot=$(realpath "$2")
candidate=$(realpath "$3")
company_binary=${4:-}
[[ "$stage" == /opt/fada/native-staging.* && "$snapshot" == "$stage"/restore-drill.* &&
   "$candidate" == "$stage"/pr3-ops.* && -s "$snapshot/goclaw.dump" && -s "$snapshot/workspaces.tar" ]]
cd "$stage"

compose() { sudo -n docker compose --project-directory "$stage" "$@"; }
container=$(compose ps -q goclaw)
[[ "$(sudo -n docker inspect --format '{{index .Config.Labels "com.docker.compose.project"}}' "$container")" == fada-native-staging ]]
image=$(sudo -n docker inspect --format '{{.Image}}' "$container")
instance=$(mktemp -d "$stage/gateway-restore.XXXXXXXX")
id="fada_restore_$(date +%s)_${instance##*.}"
tar -xf "$snapshot/workspaces.tar" -C "$instance"
# Require the restored isolated test volume to have no file-configured channels.
python3 - "$instance/data/config.json" <<'PY'
import json
import sys
from pathlib import Path
p=Path(sys.argv[1])
assert not p.exists() or not json.loads(p.read_text()).get('channels')
PY

compose exec -T postgres createdb -U fada "$id"
runtime_id=''
cleanup() {
    if [[ -n "$runtime_id" ]]; then
        sudo -n docker logs "$runtime_id" > "$instance/gateway.log" 2>&1 || true
        sudo -n docker rm -f "$runtime_id" >/dev/null
    fi
    compose exec -T postgres dropdb --if-exists -U fada "$id"
    if [[ -f "$instance/runtime.env" ]]; then rm -f "$instance/runtime.env"; fi
}
trap cleanup EXIT
compose exec -T postgres pg_restore --exit-on-error --no-owner -U fada -d "$id" < "$snapshot/goclaw.dump"
compose exec -T postgres psql -v ON_ERROR_STOP=1 -U fada -d "$id" -Atc \
    'UPDATE channel_instances SET enabled=false; UPDATE cron_jobs SET enabled=false;'

# Reuse the credentials of the staging stack to decrypt its backup.
for setting in FADA_GATEWAY_TOKEN FADA_ENCRYPTION_KEY FADA_DB_PASSWORD; do
    value=$(grep -m1 "^${setting}=" "$stage/.env" | cut -d= -f2-)
    test -n "$value"
    case "$setting" in
        FADA_GATEWAY_TOKEN) printf 'GOCLAW_GATEWAY_TOKEN=%s\n' "$value" ;;
        FADA_ENCRYPTION_KEY) printf 'GOCLAW_ENCRYPTION_KEY=%s\n' "$value" ;;
        FADA_DB_PASSWORD) printf 'GOCLAW_POSTGRES_DSN=postgres://fada:%s@postgres:5432/%s?sslmode=disable\n' "$value" "$id" ;;
    esac
done > "$instance/runtime.env"
unset value
volumes=(--mount "type=bind,src=$instance/data,dst=/app/data"
         --mount "type=bind,src=$instance/workspace,dst=/app/workspace")
runtime_options=()
if [[ -n "$company_binary" ]]; then
    company_binary=$(realpath "$company_binary")
    [[ "$company_binary" == "$candidate/goclaw-company" && -x "$company_binary" ]]
    migration=000101_fada_personal_providers
    test -s "$candidate/$migration.up.sql"
    test -s "$candidate/$migration.down.sql"
    runtime_options=(--mount "type=bind,src=$company_binary,dst=/app/goclaw,readonly"
                     --mount "type=bind,src=$candidate/$migration.up.sql,dst=/app/migrations/$migration.up.sql,readonly"
                     --mount "type=bind,src=$candidate/$migration.down.sql,dst=/app/migrations/$migration.down.sql,readonly"
                     --env GOCLAW_FADA_PERSONAL_ENABLED=1
                     --env HTTPS_PROXY=http://127.0.0.1:1 --env HTTP_PROXY=http://127.0.0.1:1)
fi
sudo -n docker run --rm --network none "${volumes[@]}" --entrypoint /bin/sh "$image" \
    -c 'chown -R goclaw:goclaw /app/data /app/workspace'
runtime_id=$(sudo -n docker run -d --name "$id" --network fada-native-staging_default \
    --env-file "$instance/runtime.env" --env GOCLAW_HOST=0.0.0.0 --env GOCLAW_PORT=18790 \
    --env GOCLAW_CONFIG=/app/data/config.json --publish 127.0.0.1:14645:18790 \
    "${volumes[@]}" "${runtime_options[@]}" \
    --memory 128m --cpus 0.4 --pids-limit 80 --security-opt no-new-privileges:true --init "$image")
rm -f "$instance/runtime.env"
cd "$candidate"
FADA_GOCLAW_PORT=14645 python3 -B - "$stage" <<'PY'
from pathlib import Path
from urllib.error import URLError
import sys
import time
from native_gateway import GatewayError, master

for attempt in range(15):
    try:
        with master(Path(sys.argv[1]),14645) as gateway:
            assert gateway.call('agents.list',{}).get('agents')
    except (OSError,GatewayError,URLError):
        if attempt==14:
            raise
        time.sleep(1)
    else:
        break
PY
if [[ -n "$company_binary" ]]; then
    [[ "$(compose exec -T postgres psql -U fada -d "$id" -Atc 'SELECT version,dirty FROM schema_migrations;')" == '101|f' ]]
    FADA_GOCLAW_PORT=14645 python3 -B tests/check_company_workspace.py "$stage"
else
    FADA_GOCLAW_PORT=14645 python3 -B tests/check_ai_lifecycle.py "$stage"
fi
printf 'PASS GoClaw gateway started from restored database and volumes at %s\n' "$instance"
