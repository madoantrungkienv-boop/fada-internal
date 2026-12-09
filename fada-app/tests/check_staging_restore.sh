#!/usr/bin/env bash
set -Eeuo pipefail
umask 077
stage=$(realpath "$1")
[[ "$stage" == /opt/fada/native-staging.* && -f "$stage/compose.yaml" ]]
cd "$stage"

compose() { sudo -n docker compose "$@"; }
postgres=$(compose ps -q postgres)
[[ "$(sudo -n docker inspect --format '{{index .Config.Labels "com.docker.compose.project"}}' "$postgres")" == fada-native-staging ]]
snapshot=$(mktemp -d "$stage/restore-drill.XXXXXXXX")
database="fada_restore_$(date +%s)_${snapshot##*.}"

compose exec -T postgres pg_dump -U fada -d fada --format=custom > "$snapshot/goclaw.dump"
compose exec -T postgres createdb -U fada "$database"
trap 'compose exec -T postgres dropdb --if-exists -U fada "$database"' EXIT
compose exec -T postgres pg_restore --exit-on-error --no-owner -U fada -d "$database" < "$snapshot/goclaw.dump"
sha256sum "$snapshot/goclaw.dump"
compose exec -T postgres psql -v ON_ERROR_STOP=1 -U fada -d "$database" -Atc '
    SELECT count(*) AS tables FROM pg_tables WHERE schemaname = $$public$$;
    SELECT count(*) AS agents FROM agents;
    SELECT count(*) AS sessions FROM sessions;
    SELECT count(*) AS skills FROM skills;'
compose exec -T goclaw tar -C /app -cf - data workspace > "$snapshot/workspaces.tar"
mkdir "$snapshot/restored-volumes"
tar -xf "$snapshot/workspaces.tar" -C "$snapshot/restored-volumes"
test -d "$snapshot/restored-volumes/data"
test -d "$snapshot/restored-volumes/workspace"
printf 'Restored volume files: '
find "$snapshot/restored-volumes" -type f | wc -l
printf 'PASS staging PostgreSQL restore and volume archive extraction in %s\n' "$snapshot"
