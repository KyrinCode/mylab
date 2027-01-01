#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

RUNS="${RUNS:-10}"
OUT="${OUT:-$ROOT/out/compare}"
DOCKER="${DOCKER:-sudo -E docker}"
COMPOSE="${COMPOSE:-sudo -E docker compose}"

mkdir -p "$ROOT/bin" "$OUT"
go build -o "$ROOT/bin/node" ./cmd/node
go build -o "$ROOT/bin/bootnode" ./cmd/bootnode
go build -o "$ROOT/bin/analyze" ./cmd/analyze
$DOCKER build -t gossip-discovery:local -f deploy/Dockerfile .

compose() {
  $COMPOSE -f deploy/compose.yml --profile "$COMPOSE_PROFILE" "$@"
}

wait_nodes() {
  local i running
  for i in $(seq 1 90); do
    running="$(compose ps --status running --format '{{.Service}}' || true)"
    if ! printf '%s\n' "$running" | grep -q '^node'; then
      return 0
    fi
    sleep 0.5
  done
  echo "timed out waiting for nodes" >&2
  compose logs --no-color | tail -n 80 >&2 || true
  return 1
}

prepare_dir() {
  local dir="$1"
  rm -rf "$dir"
  mkdir -p "$dir"
  chmod 777 "$dir"
  export RUN_DIR="$dir"
}

run_compose() {
  local dir="$1"
  shift
  prepare_dir "$dir"
  compose down --remove-orphans >/dev/null 2>&1 || true
  compose up -d "$@"
  wait_nodes
  compose logs --no-color >"$dir/compose.log"
  compose down --remove-orphans >/dev/null 2>&1 || true
}

require_files() {
  local dir="$1"
  shift
  local name
  for name in "$@"; do
    if [[ ! -s "$dir/$name" ]]; then
      echo "missing $name in $dir" >&2
      return 1
    fi
  done
}

local_network() {
  local id
  id="$(compose ps -q node-1 || true)"
  if [[ -z "$id" ]]; then
    id="$($DOCKER ps -aq --filter name=gossip-discovery-node-1 | head -n 1)"
  fi
  $DOCKER inspect -f '{{range $name, $_ := .NetworkSettings.Networks}}{{$name}}{{end}}' "$id"
}

run_kill() {
  local dir="$1"
  local mode="$2"
  prepare_dir "$dir"
  export DISCOVERY=dht DHT_MODE="$mode" DURATION=28s PUBLISH_DELAY=8s PUBLISH_COUNT=0 PUBLISH_INTERVAL=300ms
  export WAIT_BOOTSTRAP_FILE=/data/bootnode.addr COMPOSE_PROFILE=local-dht
  compose down --remove-orphans >/dev/null 2>&1 || true
  compose up -d
  sleep 12
  compose stop bootnode >/dev/null
  sleep 2
  local network survivor boot
  network="$(local_network)"
  survivor="$(tr -d '[:space:]' < "$dir/node-1.addr")"
  boot="$(tr -d '[:space:]' < "$dir/bootnode.addr")"
  $DOCKER run --rm --network "$network" -v "$dir:/data" gossip-discovery:local \
    node --name joiner-survivor --discovery dht --dht-mode "$mode" --bootstrap "$survivor" \
    --events /data/joiner-survivor.jsonl --publish-delay 2s --publish-interval 300ms --count 0 --duration 10s &
  $DOCKER run --rm --network "$network" -v "$dir:/data" gossip-discovery:local \
    node --name joiner-dead-boot --discovery dht --dht-mode "$mode" --bootstrap "$boot" \
    --events /data/joiner-dead-boot.jsonl --publish-delay 2s --publish-interval 300ms --count 0 --duration 10s &
  wait_nodes
  wait
  compose down --remove-orphans >/dev/null 2>&1 || true
}

run_kill_subnets() {
  local dir="$1"
  prepare_dir "$dir"
  export DISCOVERY=dht DHT_MODE=server DURATION=28s PUBLISH_DELAY=6s PUBLISH_COUNT=0 PUBLISH_INTERVAL=300ms
  export WAIT_BOOTSTRAP_FILE=/data/bootnode.addr COMPOSE_PROFILE=subnets-dht
  compose down --remove-orphans >/dev/null 2>&1 || true
  compose up -d
  sleep 14
  date +%s%N >"$dir/bootnode-killed-at"
  compose stop bootnode-subnets >/dev/null
  wait_nodes
  compose logs --no-color >"$dir/compose.log"
  compose down --remove-orphans >/dev/null 2>&1 || true
}

check_host_prereqs() {
  local missing=0
  if [[ -f /proc/sys/net/bridge/bridge-nf-call-iptables ]]; then
    local bridge_nf
    bridge_nf="$(cat /proc/sys/net/bridge/bridge-nf-call-iptables)"
    if [[ "$bridge_nf" != "0" ]]; then
      echo "host prerequisite missing: net.bridge.bridge-nf-call-iptables=$bridge_nf (need 0)" >&2
      missing=1
    fi
  fi
  if command -v iptables-legacy >/dev/null 2>&1; then
    local policy
    policy="$(sudo iptables-legacy -L FORWARD -n | awk '/^Chain FORWARD/{print $4}' | tr -d ')')"
    if [[ "$policy" == "DROP" ]]; then
      echo "host prerequisite missing: iptables-legacy FORWARD policy is DROP (need ACCEPT)" >&2
      missing=1
    fi
  fi
  if [[ "$missing" -eq 0 ]]; then
    return 0
  fi
  if [[ "${APPLY_HOST_NET:-}" == "1" ]]; then
    echo "APPLY_HOST_NET=1: applying host forwarding settings" >&2
    if [[ -f /proc/sys/net/bridge/bridge-nf-call-iptables ]]; then
      echo 0 | sudo tee /proc/sys/net/bridge/bridge-nf-call-iptables >/dev/null
    fi
    if command -v iptables-legacy >/dev/null 2>&1; then
      sudo iptables-legacy -P FORWARD ACCEPT
    fi
    return 0
  fi
  echo "Docker scenarios need the host settings documented in README 运行. Rerun with APPLY_HOST_NET=1 to apply them." >&2
  exit 1
}

run_scenario() {
  local scenario="$1"
  local run="$2"
  local dir="$OUT/$scenario/run-$(printf '%02d' "$run")"
  printf '[compare] scenario=%s run=%s\n' "$scenario" "$run"
  unset DISCOVERY DHT_MODE RENDEZVOUS_1 RENDEZVOUS_2 RENDEZVOUS_3 RENDEZVOUS_4 RENDEZVOUS_5
  unset WAIT_BOOTSTRAP_FILE DURATION PUBLISH_DELAY PUBLISH_COUNT PUBLISH_INTERVAL COMPOSE_PROFILE
  case "$scenario" in
    mdns)
      export DISCOVERY=mdns DURATION=12s PUBLISH_DELAY=3s PUBLISH_COUNT=8 COMPOSE_PROFILE=local
      run_compose "$dir"
      ;;
    dht-server)
      export DISCOVERY=dht DHT_MODE=server DURATION=18s PUBLISH_DELAY=8s PUBLISH_COUNT=8 WAIT_BOOTSTRAP_FILE=/data/bootnode.addr COMPOSE_PROFILE=local-dht
      run_compose "$dir"
      ;;
    dht-auto)
      export DISCOVERY=dht DHT_MODE=auto DURATION=18s PUBLISH_DELAY=8s PUBLISH_COUNT=8 WAIT_BOOTSTRAP_FILE=/data/bootnode.addr COMPOSE_PROFILE=local-dht
      run_compose "$dir"
      ;;
    both)
      export DISCOVERY=both DHT_MODE=server DURATION=16s PUBLISH_DELAY=6s PUBLISH_COUNT=8 WAIT_BOOTSTRAP_FILE=/data/bootnode.addr COMPOSE_PROFILE=local-dht
      run_compose "$dir"
      ;;
    wrong-rendezvous|wrong-rendezvous-auto)
      mode=server
      [[ "$scenario" == "wrong-rendezvous-auto" ]] && mode=auto
      export DISCOVERY=dht DHT_MODE="$mode" DURATION=14s PUBLISH_DELAY=8s PUBLISH_COUNT=4 WAIT_BOOTSTRAP_FILE=/data/bootnode.addr COMPOSE_PROFILE=local-dht
      export RENDEZVOUS_1=mylab/gossip-discovery/wrong-1 RENDEZVOUS_2=mylab/gossip-discovery/wrong-2
      export RENDEZVOUS_3=mylab/gossip-discovery/wrong-3 RENDEZVOUS_4=mylab/gossip-discovery/wrong-4
      export RENDEZVOUS_5=mylab/gossip-discovery/wrong-5
      run_compose "$dir"
      ;;
    no-bootstrap)
      export DISCOVERY=dht DHT_MODE=server DURATION=18s PUBLISH_DELAY=8s PUBLISH_COUNT=8 COMPOSE_PROFILE=local
      run_compose "$dir"
      ;;
    kill-bootnode) run_kill "$dir" server ;;
    kill-bootnode-auto) run_kill "$dir" auto ;;
    mdns-subnets)
      export DISCOVERY=mdns DURATION=12s PUBLISH_DELAY=3s COMPOSE_PROFILE=subnets
      run_compose "$dir"
      ;;
    dht-subnets)
      export DISCOVERY=dht DHT_MODE=server DURATION=28s PUBLISH_DELAY=12s WAIT_BOOTSTRAP_FILE=/data/bootnode.addr COMPOSE_PROFILE=subnets-dht
      run_compose "$dir"
      ;;
    dht-subnets-kill-bootnode) run_kill_subnets "$dir" ;;
    *)
      echo "unknown scenario $scenario" >&2
      exit 1
      ;;
  esac
  local expect peers_flag=--require-peers
  case "$scenario" in
    mdns-subnets|dht-subnets|dht-subnets-kill-bootnode)
      expect="node-a-1.jsonl,node-a-2.jsonl,node-a-3.jsonl,node-b-1.jsonl,node-b-2.jsonl"
      ;;
    kill-bootnode|kill-bootnode-auto)
      expect="node-1.jsonl,node-2.jsonl,node-3.jsonl,node-4.jsonl,node-5.jsonl,joiner-survivor.jsonl,joiner-dead-boot.jsonl"
      ;;
    no-bootstrap|wrong-rendezvous-auto)
      expect="node-1.jsonl,node-2.jsonl,node-3.jsonl,node-4.jsonl,node-5.jsonl"
      peers_flag=""
      ;;
    *)
      expect="node-1.jsonl,node-2.jsonl,node-3.jsonl,node-4.jsonl,node-5.jsonl"
      ;;
  esac
  "$ROOT/bin/analyze" --dir "$dir" --expect "$expect" $peers_flag --json >"$dir/metrics.json"
}

if ! $DOCKER info >/dev/null 2>&1; then
  echo "Docker is required for compare.sh" >&2
  exit 1
fi

check_host_prereqs

scenarios=(${SCENARIOS:-mdns dht-server dht-auto both wrong-rendezvous wrong-rendezvous-auto no-bootstrap kill-bootnode kill-bootnode-auto mdns-subnets dht-subnets dht-subnets-kill-bootnode})

for scenario in "${scenarios[@]}"; do
  for run in $(seq 1 "$RUNS"); do
    run_scenario "$scenario" "$run"
  done
  echo "===== $scenario ====="
  expect="node-1.jsonl,node-2.jsonl,node-3.jsonl,node-4.jsonl,node-5.jsonl"
  peers_flag=--require-peers
  case "$scenario" in
    mdns-subnets|dht-subnets|dht-subnets-kill-bootnode)
      expect="node-a-1.jsonl,node-a-2.jsonl,node-a-3.jsonl,node-b-1.jsonl,node-b-2.jsonl"
      ;;
    kill-bootnode|kill-bootnode-auto)
      expect="node-1.jsonl,node-2.jsonl,node-3.jsonl,node-4.jsonl,node-5.jsonl,joiner-survivor.jsonl,joiner-dead-boot.jsonl"
      ;;
    no-bootstrap|wrong-rendezvous-auto) peers_flag="" ;;
  esac
  "$ROOT/bin/analyze" --runs "$OUT/$scenario" --expect "$expect" $peers_flag
done
