#!/usr/bin/env bash
set -Eeuo pipefail
umask 077
stage=$(realpath "$1")
candidate=$(realpath "$2")
[[ "$stage" == /opt/fada/native-staging.* && "$candidate" == "$stage"/pr3-ops.* ]]
cd "$candidate"
mkdir -m 700 fixture
grep '^FADA_GATEWAY_TOKEN=' "$stage/.env" > fixture/.env
test -s fixture/.env
export FADA_ROOT="$candidate/fixture" FADA_PORT=14643 FADA_GOCLAW_PORT=14631
export FADA_ORIGIN=http://localhost:14642 FADA_GOCLAW_URL=http://127.0.0.1:14631
python3 -B tests/check_access.py --seed
python3 -B deployment/native_nginx.py deployment/fada.nginx.conf nginx-base.conf "$candidate/ui" stage
sed -e 's/14632/14642/g' -e 's/14633/14643/g' -e 's/^pid nginx.pid;/pid nginx-workflow.pid;/' nginx-base.conf > nginx.conf
nginx -p "$candidate" -c "$candidate/nginx.conf" -t
nohup python3 -B portal.py >portal.log 2>&1 </dev/null &
echo $! > portal.pid
nginx -p "$candidate" -c "$candidate/nginx.conf"
curl --retry 8 --retry-all-errors --retry-delay 1 -fsS http://127.0.0.1:14642/health
echo
