#!/usr/bin/env bash
# Check contracts/schemas against the snapshots of a git ref, using a schema registry (Karapace).
# contracts/schemas dosyalarını bir git referansının anlık görüntülerine karşı şema kaydıyla kontrol eder.
#
#   scripts/schema_compat.sh [REF=HEAD] [REGISTRY_URL=http://localhost:18081]
#
# 1. the snapshots must match the code (`make schemas`)       / anlık görüntüler kodla aynı olmalı
# 2. REF's snapshots are registered (idempotent), then every current snapshot is checked against them
#    (BACKWARD_TRANSITIVE + "enum values are never removed")  / REF şemaları kaydedilir, güncel şemalar kontrol edilir
set -euo pipefail
REF="${1:-HEAD}"
URL="${2:-http://localhost:18081}"
PY="${PY:-.venv/bin/python}"
BASE="$(mktemp -d)"
trap 'rm -rf "$BASE"' EXIT
for f in $(git ls-tree --name-only "$REF" contracts/schemas/ 2>/dev/null); do
  git show "$REF:$f" > "$BASE/$(basename "$f")"
done
echo "baseline: $REF ($(find "$BASE" -name '*.json' | wc -l | tr -d ' ') subjects)"
"$PY" -m finflow_common.events.registry check
"$PY" -m finflow_common.events.registry compat --baseline "$BASE" --url "$URL"
