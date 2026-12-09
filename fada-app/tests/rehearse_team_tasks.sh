#!/usr/bin/env bash
set -Eeuo pipefail
umask 077
candidate=$(realpath "$1")
[[ "$candidate" == /opt/fada/native-staging.*/task-trial.* && -f "$candidate/portal.py" ]]
cd /opt/fada

# Product data is read only. The rehearsal databases are never assigned to a Gateway.
source_db=$(sed -n 's/^FADA_COMPANY_DB=//p' .env)
[[ "$source_db" =~ ^fada_company_[a-z0-9]+$ ]]
tenant=$(<company-tenant-id)
suffix=$(basename "$candidate" | sed 's/^.*\.//' | tr '[:upper:]' '[:lower:]')
[[ "$suffix" =~ ^[a-z0-9]+$ ]]
actual_db=fada_task_trial_${suffix}a
fixture_db=fada_task_trial_${suffix}b

python3 -B - "$candidate/product.sqlite3" <<'PY'
from contextlib import closing
import sqlite3
import sys
with closing(sqlite3.connect('file:portal.sqlite3?mode=ro', uri=True)) as source, \
        closing(sqlite3.connect(sys.argv[1])) as target:
    source.backup(target)
    assert target.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
PY
sudo -n docker compose exec -T postgres pg_dump -U fada -d "$source_db" -Fc > "$candidate/gateway.dump"
for name in "$actual_db" "$fixture_db"; do
    sudo -n docker compose exec -T postgres createdb -U fada "$name"
    sudo -n docker compose exec -T postgres pg_restore --exit-on-error --no-owner -U fada -d "$name" < "$candidate/gateway.dump"
done
printf '%s\n' "$actual_db" "$fixture_db" > "$candidate/trial-databases"

trial() {
    local database=$1
    shift
    python3 -B "$candidate/deployment/trial_team_tasks.py" --tenant "$tenant" "$@" -- \
        sudo -n docker compose exec -T postgres psql -U fada -d "$database"
}

printf 'Production snapshot row counts\n'
trial "$actual_db" --source "$candidate/product.sqlite3"
trial "$actual_db" --source "$candidate/product.sqlite3"

mkdir "$candidate/fixture" "$candidate/restored"
FADA_ROOT="$candidate/fixture" python3 -B "$candidate/tests/check_team_tasks_trial.py" seed
cp "$candidate/fixture/bootstrap-roles.json" "$candidate/restored/"
printf 'Synthetic workflow snapshot row counts\n'
trial "$fixture_db" --source "$candidate/fixture/portal.sqlite3" --restore "$candidate/restored/portal.sqlite3"
FADA_ROOT="$candidate/restored" python3 -B "$candidate/tests/check_team_tasks_trial.py" verify "$candidate/fixture"
if trial "$fixture_db" --source "$candidate/restored/portal.sqlite3" > "$candidate/rejected.log" 2>&1; then
    printf 'A changed snapshot unexpectedly altered the trial\n' >&2
    exit 1
fi
trial "$fixture_db" --source "$candidate/fixture/portal.sqlite3"
printf 'PASS same-snapshot rerun, changed-snapshot rejection and no partial import\n'
