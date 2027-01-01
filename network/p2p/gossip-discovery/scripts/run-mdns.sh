#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

NODES="${NODES:-5}"
DURATION="${DURATION:-12s}"
OUT="${OUT:-$ROOT/out/mdns}"

mkdir -p "$ROOT/bin" "$OUT"
go build -o "$ROOT/bin/node" ./cmd/node
go build -o "$ROOT/bin/analyze" ./cmd/analyze

pids=()
cleanup() {
  for pid in "${pids[@]:-}"; do
    kill "$pid" 2>/dev/null || true
  done
  wait || true
}
trap cleanup EXIT

for i in $(seq 1 "$NODES"); do
  "$ROOT/bin/node" \
    --name "node-$i" \
    --discovery mdns \
    --listen /ip4/0.0.0.0/tcp/0 \
    --publish-delay 3s \
    --publish-interval 200ms \
    --count 8 \
    --duration "$DURATION" \
    --events "$OUT/node-$i.jsonl" \
    >"$OUT/node-$i.addr" 2>"$OUT/node-$i.log" &
  pids+=("$!")
done

wait
trap - EXIT
"$ROOT/bin/analyze" --dir "$OUT"
