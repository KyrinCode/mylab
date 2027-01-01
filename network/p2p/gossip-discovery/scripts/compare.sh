#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

NODES="${NODES:-5}"
RUNS="${RUNS:-10}"
OUT="${OUT:-$ROOT/out/compare}"

mkdir -p "$ROOT/bin" "$OUT"
go build -o "$ROOT/bin/node" ./cmd/node
go build -o "$ROOT/bin/bootnode" ./cmd/bootnode
go build -o "$ROOT/bin/analyze" ./cmd/analyze

log() { printf '[compare] %s\n' "$*"; }

wait_file() {
  local path="$1"
  local i
  for i in $(seq 1 80); do
    if [[ -s "$path" ]]; then
      return 0
    fi
    sleep 0.1
  done
  echo "timed out waiting for $path" >&2
  return 1
}

start_bootnode() {
  local dir="$1"
  "$ROOT/bin/bootnode" \
    --listen /ip4/127.0.0.1/tcp/0 \
    --key-file "$dir/bootnode.key" \
    --addr-file "$dir/bootnode.addr" \
    >"$dir/bootnode.log" 2>"$dir/bootnode.err" &
  echo $! >"$dir/bootnode.pid"
  wait_file "$dir/bootnode.addr"
}

start_node() {
  local dir="$1"
  local name="$2"
  shift 2
  "$ROOT/bin/node" --name "$name" --events "$dir/${name}.jsonl" "$@" \
    >"$dir/${name}.addr" 2>"$dir/${name}.log" &
  echo $! >>"$dir/node.pids"
}

stop_pids() {
  local dir="$1"
  if [[ -f "$dir/bootnode.pid" ]]; then
    kill "$(cat "$dir/bootnode.pid")" 2>/dev/null || true
  fi
  if [[ -f "$dir/node.pids" ]]; then
    while read -r pid; do
      kill "$pid" 2>/dev/null || true
    done <"$dir/node.pids"
  fi
  wait || true
}

run_mdns() {
  local dir="$1"
  local i
  : >"$dir/node.pids"
  for i in $(seq 1 "$NODES"); do
    start_node "$dir" "node-$i" \
      --discovery mdns \
      --listen /ip4/0.0.0.0/tcp/0 \
      --publish-delay 3s \
      --publish-interval 200ms \
      --count 8 \
      --duration 12s
  done
  wait_nodes "$dir"
}

run_dht() {
  local dir="$1"
  local mode="$2"
  local rendezvous="$3"
  local bootstrap_mode="$4"
  local i bootstrap=""
  : >"$dir/node.pids"
  if [[ "$bootstrap_mode" == "with-bootnode" ]]; then
    start_bootnode "$dir"
    bootstrap="$(tr -d '[:space:]' < "$dir/bootnode.addr")"
  fi
  for i in $(seq 1 "$NODES"); do
    start_node "$dir" "node-$i" \
      --discovery dht \
      --dht-mode "$mode" \
      --rendezvous "$rendezvous" \
      --bootstrap "$bootstrap" \
      --listen /ip4/127.0.0.1/tcp/0 \
      --publish-delay 8s \
      --publish-interval 200ms \
      --count 8 \
      --duration 18s
  done
  wait_nodes "$dir"
}

run_both() {
  local dir="$1"
  local i bootstrap
  : >"$dir/node.pids"
  start_bootnode "$dir"
  bootstrap="$(tr -d '[:space:]' < "$dir/bootnode.addr")"
  for i in $(seq 1 "$NODES"); do
    start_node "$dir" "node-$i" \
      --discovery both \
      --dht-mode server \
      --bootstrap "$bootstrap" \
      --listen /ip4/0.0.0.0/tcp/0 \
      --publish-delay 6s \
      --publish-interval 200ms \
      --count 8 \
      --duration 16s
  done
  wait_nodes "$dir"
}

run_wrong_rendezvous() {
  local dir="$1"
  local i bootstrap
  : >"$dir/node.pids"
  start_bootnode "$dir"
  bootstrap="$(tr -d '[:space:]' < "$dir/bootnode.addr")"
  for i in $(seq 1 "$NODES"); do
    start_node "$dir" "node-$i" \
      --discovery dht \
      --dht-mode server \
      --rendezvous "mylab/gossip-discovery/wrong-$i" \
      --bootstrap "$bootstrap" \
      --listen /ip4/127.0.0.1/tcp/0 \
      --publish-delay 8s \
      --publish-interval 200ms \
      --count 4 \
      --duration 14s
  done
  wait_nodes "$dir"
}

run_kill_bootnode() {
  local dir="$1"
  local i bootstrap survivor
  : >"$dir/node.pids"
  start_bootnode "$dir"
  bootstrap="$(tr -d '[:space:]' < "$dir/bootnode.addr")"
  for i in $(seq 1 "$NODES"); do
    start_node "$dir" "node-$i" \
      --discovery dht \
      --dht-mode server \
      --bootstrap "$bootstrap" \
      --listen /ip4/127.0.0.1/tcp/0 \
      --addr-file "$dir/node-$i.addr" \
      --publish-delay 8s \
      --publish-interval 300ms \
      --count 0 \
      --duration 28s
  done

  sleep 12
  log "killing bootnode for $(basename "$dir")"
  kill "$(cat "$dir/bootnode.pid")" 2>/dev/null || true

  sleep 3
  start_node "$dir" "joiner-dead-boot" \
    --discovery dht \
    --dht-mode server \
    --bootstrap "$bootstrap" \
    --listen /ip4/127.0.0.1/tcp/0 \
    --publish-delay 2s \
    --publish-interval 300ms \
    --count 0 \
    --duration 12s

  wait_file "$dir/node-1.addr"
  survivor="$(tr -d '[:space:]' < "$dir/node-1.addr")"
  start_node "$dir" "joiner-survivor" \
    --discovery dht \
    --dht-mode server \
    --bootstrap "$survivor" \
    --listen /ip4/127.0.0.1/tcp/0 \
    --publish-delay 2s \
    --publish-interval 300ms \
    --count 0 \
    --duration 10s

  wait_nodes "$dir"
}

wait_nodes() {
  local dir="$1"
  local pid
  if [[ -f "$dir/node.pids" ]]; then
    while read -r pid; do
      wait "$pid" || true
    done <"$dir/node.pids"
  fi
}

run_scenario() {
  local scenario="$1"
  local run="$2"
  local dir="$OUT/$scenario/run-$(printf '%02d' "$run")"
  rm -rf "$dir"
  mkdir -p "$dir"
  log "scenario=$scenario run=$run"
  case "$scenario" in
    mdns) run_mdns "$dir" ;;
    dht-server) run_dht "$dir" server "mylab/gossip-discovery/v1" with-bootnode ;;
    dht-auto) run_dht "$dir" auto "mylab/gossip-discovery/v1" with-bootnode ;;
    both) run_both "$dir" ;;
    wrong-rendezvous) run_wrong_rendezvous "$dir" ;;
    no-bootstrap) run_dht "$dir" server "mylab/gossip-discovery/v1" no-bootnode ;;
    kill-bootnode) run_kill_bootnode "$dir" ;;
    *) echo "unknown scenario $scenario" >&2; exit 1 ;;
  esac
  stop_pids "$dir"
  "$ROOT/bin/analyze" --dir "$dir" --json >"$dir/metrics.json" || true
}

scenarios=(${SCENARIOS:-mdns dht-server dht-auto both wrong-rendezvous no-bootstrap kill-bootnode})
for scenario in "${scenarios[@]}"; do
  for run in $(seq 1 "$RUNS"); do
    run_scenario "$scenario" "$run"
  done
  echo "===== $scenario ====="
  "$ROOT/bin/analyze" --runs "$OUT/$scenario"
  if [[ "$scenario" == "kill-bootnode" ]]; then
    echo "----- kill-bootnode joiners -----"
    for run_dir in "$OUT/$scenario"/run-*; do
      echo "$(basename "$run_dir")"
      for joiner in joiner-dead-boot joiner-survivor; do
        f="$run_dir/${joiner}.jsonl"
        if [[ -f "$f" ]]; then
          peers=$(grep -c '"type":"peer_connected"' "$f" || true)
          discovered=$(grep -c '"type":"peer_discovered"' "$f" || true)
          mesh=$(grep -c '"type":"mesh_peer"' "$f" || true)
          recv=$(grep -c '"type":"message_received"' "$f" || true)
          echo "  $joiner connected_events=$peers discovered_events=$discovered mesh=$mesh received=$recv"
        fi
      done
    done
  fi
done
