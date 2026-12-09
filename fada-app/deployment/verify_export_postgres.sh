#!/usr/bin/env bash
set -Eeuo pipefail
cd /opt/fada/native-staging.ZmyQCky2
sudo -n docker compose up -d --wait postgres
name=fada_export_check_$(date +%s)
cleanup() {
    sudo -n docker compose exec -T postgres dropdb --if-exists -U fada "$name"
    sudo -n docker compose stop postgres >/dev/null
}
trap cleanup EXIT
sudo -n docker compose exec -T postgres createdb -U fada "$name"
sudo -n docker compose exec -T postgres pg_restore --exit-on-error --no-owner -U fada -d "$name" < "$1/snapshot/postgres/goclaw.dump"
sudo -n docker compose exec -T postgres psql -v ON_ERROR_STOP=1 -U fada -d "$name" -Atc \
    "SELECT 'tables='||count(*) FROM pg_tables WHERE schemaname='public'; SELECT 'agents='||count(*) FROM agents; SELECT 'sessions='||count(*) FROM sessions; SELECT 'skills='||count(*) FROM skills;"
echo 'PostgreSQL restore passed'
