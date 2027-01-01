#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

NODES="${NODES:-5}"
DURATION="${DURATION:-18s}"
DHT_MODE="${DHT_MODE:-server}"
OUT="${OUT:-$ROOT/out/dht}"

mkdir -p "$ROOT/bin" "$OUT"
rm -f "$OUT/bootnode.addr"
go build -o "$ROOT/bin/node" ./cmd/node
go build -o "$ROOT/bin/bootnode" ./cmd/bootnode
go build -o "$ROOT/bin/analyze" ./cmd/analyze

pids=()
cleanup() {
  for pid in "${pids[@]:-}"; do
    kill "$pid" 2>/dev/null || true
  done
  wait || true
}
trap cleanup EXIT

"$ROOT/bin/bootnode" \
  --listen /ip4/127.0.0.1/tcp/0 \
  --key-file "$OUT/bootnode.key" \
  --addr-file "$OUT/bootnode.addr" \
  >"$OUT/bootnode.log" 2>"$OUT/bootnode.err" &
pids+=("$!")

for _ in $(seq 1 50); do
  if [[ -s "$OUT/bootnode.addr" ]]; then
    break
  fi
  sleep 0.1
done
BOOTSTRAP="$(tr -d '[:space:]' < "$OUT/bootnode.addr")"
if [[ -z "$BOOTSTRAP" ]]; then
  echo "bootnode did not publish an address" >&2
  exit 1
fi

for i in $(seq 1 "$NODES"); do
  "$ROOT/bin/node" \
    --name "node-$i" \
    --discovery dht \
    --dht-mode "$DHT_MODE" \
    --bootstrap "$BOOTSTRAP" \
    --listen /ip4/127.0.0.1/tcp/0 \
    --publish-delay 8s \
    --publish-interval 200ms \
    --count 8 \
    --duration "$DURATION" \
    --events "$OUT/node-$i.jsonl" \
    >"$OUT/node-$i.addr" 2>"$OUT/node-$i.log" &
  pids+=("$!")
done

for pid in "${pids[@]:1}"; do
  wait "$pid"
done
kill "${pids[0]}" 2>/dev/null || true
wait "${pids[0]}" 2>/dev/null || true
trap - EXIT
"$ROOT/bin/analyze" --dir "$OUT"
