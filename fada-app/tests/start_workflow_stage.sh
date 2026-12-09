#!/usr/bin/env bash
set -Eeuo pipefail
umask 077
stage=$(realpath "$1")
candidate=$(realpath "$2")
[[ "$stage" == /opt/fada/native-staging.* && "$candidate" == "$stage"/pr3-ops.* ]]
cd "$candidate"
web_port=${FADA_STAGE_WEB_PORT:-14642}
portal_port=${FADA_STAGE_PORTAL_PORT:-14643}
[[ "$web_port" =~ ^146[0-9]{2}$ && "$portal_port" =~ ^146[0-9]{2}$ ]]
[[ "$web_port" != "$portal_port" ]]
mkdir -m 700 fixture
grep '^FADA_GATEWAY_TOKEN=' "$stage/.env" > fixture/.env
test -s fixture/.env
export FADA_ROOT="$candidate/fixture" FADA_PORT="$portal_port" FADA_GOCLAW_PORT=14631
export FADA_ORIGIN="http://localhost:$web_port" FADA_GOCLAW_URL=http://127.0.0.1:14631
python3 -B tests/check_access.py --seed
python3 -B deployment/native_nginx.py deployment/fada.nginx.conf nginx-base.conf "$candidate/ui" stage
sed -e "s/14632/$web_port/g" -e "s/14633/$portal_port/g" -e 's/^pid nginx.pid;/pid nginx-workflow.pid;/' nginx-base.conf > nginx.conf
nginx -p "$candidate" -c "$candidate/nginx.conf" -t
nohup python3 -B portal.py >portal.log 2>&1 </dev/null &
echo $! > portal.pid
nginx -p "$candidate" -c "$candidate/nginx.conf"
curl --retry 8 --retry-all-errors --retry-delay 1 -fsS "http://127.0.0.1:$web_port/health"
echo
