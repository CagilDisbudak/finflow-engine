#!/usr/bin/env bash
# Run one Locust profile with the DB/Kafka monitor alongside.
# Bir Locust profilini izleyiciyle birlikte çalıştırır.  Usage: loadtest/run.sh <users> <spawn-rate> <duration>
set -euo pipefail
cd "$(dirname "$0")/.."
U=$1; R=$2; T=$3
mkdir -p loadtest/results/raw
secs=$(( $(echo "$T" | sed 's/m//') * 60 + 20 ))
.venv/bin/python loadtest/monitor.py --seconds "$secs" --out "loadtest/results/raw/monitor-u$U.csv" >/dev/null 2>&1 &
MON=$!
date -u +%Y-%m-%dT%H:%M:%S+00:00 > "loadtest/results/raw/u$U.start"
.venv/bin/python -m locust -f loadtest/locustfile.py --headless -u "$U" -r "$R" -t "$T" --host http://localhost:8800 \
  --csv "loadtest/results/raw/u$U" --html "loadtest/results/u$U.html" --only-summary 2>&1 \
  | grep -vE "rdkafka|^%[0-9]" > "loadtest/results/raw/u$U.log" || true
date -u +%Y-%m-%dT%H:%M:%S+00:00 > "loadtest/results/raw/u$U.end"
wait $MON || true
grep -E "\[finflow\]" "loadtest/results/raw/u$U.log" || tail -5 "loadtest/results/raw/u$U.log"
