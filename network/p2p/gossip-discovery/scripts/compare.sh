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

log() { printf '[compare] %s\n' "$*"; }

compose_local() {
  $COMPOSE -f deploy/compose.local.yml ${COMPOSE_PROFILES:+--profile "$COMPOSE_PROFILES"} "$@"
}

compose_subnets() {
  $COMPOSE -f deploy/compose.subnets.yml ${COMPOSE_PROFILES:+--profile "$COMPOSE_PROFILES"} "$@"
}

wait_nodes() {
  local compose_fn="$1"
  local i running
  for i in $(seq 1 90); do
    running="$($compose_fn ps --status running --format '{{.Service}}' || true)"
    if ! printf '%s\n' "$running" | grep -q '^node'; then
      return 0
    fi
    sleep 0.5
  done
  echo "timed out waiting for nodes" >&2
  $compose_fn ps || true
  $compose_fn logs --no-color | tail -n 80 || true
  return 1
}

run_compose() {
  local scenario="$1"
  local run_dir="$2"
  local compose_fn="$3"
  shift 3
  rm -rf "$run_dir"
  mkdir -p "$run_dir"
  chmod 777 "$run_dir"
  export RUN_DIR="$run_dir"
  $compose_fn down --remove-orphans >/dev/null 2>&1 || true
  $compose_fn up -d "$@"
  wait_nodes "$compose_fn"
  $compose_fn logs --no-color >"$run_dir/compose.log" || true
  if ! ls "$run_dir"/node-*.jsonl >/dev/null 2>&1; then
    echo "no node event files in $run_dir" >&2
    cat "$run_dir/compose.log" >&2 || true
    $compose_fn down --remove-orphans >/dev/null 2>&1 || true
    return 1
  fi
  $compose_fn down --remove-orphans >/dev/null 2>&1 || true
}

legacy_forward_policy() {
  if ! command -v iptables-legacy >/dev/null 2>&1; then
    echo "ACCEPT"
    return 0
  fi
  sudo iptables-legacy -L FORWARD -n | awk '/^Chain FORWARD/{print $4}' | tr -d ')'
}

check_subnet_prereqs() {
  local missing=0
  local bridge_nf=""
  local forward_policy
  if [[ -f /proc/sys/net/bridge/bridge-nf-call-iptables ]]; then
    bridge_nf="$(cat /proc/sys/net/bridge/bridge-nf-call-iptables)"
    if [[ "$bridge_nf" != "0" ]]; then
      echo "subnet prerequisite missing: net.bridge.bridge-nf-call-iptables=$bridge_nf (need 0)" >&2
      missing=1
    fi
  fi
  forward_policy="$(legacy_forward_policy)"
  if [[ "$forward_policy" == "DROP" ]]; then
    echo "subnet prerequisite missing: iptables-legacy FORWARD policy is DROP (need ACCEPT)" >&2
    missing=1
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
  cat >&2 <<'EOF'
Two-subnet scenarios need host forwarding settings before they can run.
See the README section 运行 for why these are required, and how to apply or revert them.
To let this script apply them, rerun with APPLY_HOST_NET=1.
EOF
  exit 1
}

needs_subnet_prereqs() {
  local scenario
  for scenario in "$@"; do
    case "$scenario" in
      mdns-subnets|dht-subnets|dht-subnets-kill-bootnode) return 0 ;;
    esac
  done
  return 1
}

run_kill_subnets() {
  local run_dir="$1"
  rm -rf "$run_dir"
  mkdir -p "$run_dir"
  chmod 777 "$run_dir"
  export RUN_DIR="$run_dir"
  export DISCOVERY=dht DHT_MODE=server DURATION=28s PUBLISH_DELAY=6s PUBLISH_COUNT=0 PUBLISH_INTERVAL=300ms
  export WAIT_BOOTSTRAP_FILE=/data/bootnode.addr
  export COMPOSE_PROFILES=dht
  compose_subnets down --remove-orphans >/dev/null 2>&1 || true
  compose_subnets up -d
  sleep 14
  date +%s%N >"$run_dir/bootnode-killed-at"
  compose_subnets stop bootnode >/dev/null
  wait_nodes compose_subnets
  compose_subnets logs --no-color >"$run_dir/compose.log" || true
  compose_subnets down --remove-orphans >/dev/null 2>&1 || true
  unset COMPOSE_PROFILES
}

summarize_kill_subnets() {
  local run_dir="$1"
  python3 - "$run_dir" <<'PY'
import json, os, sys
run = sys.argv[1]
killed = int(open(os.path.join(run, "bootnode-killed-at")).read().strip())
ids = {}
published_after = {}
received_after = 0
expected_after = 0
cross_recv = 0
cross_exp = 0
traces = []
for name in sorted(os.listdir(run)):
    if not (name.startswith("node-") and name.endswith(".jsonl")):
        continue
    path = os.path.join(run, name)
    node = name[:-6]
    traces.append(node)
    for line in open(path):
        ev = json.loads(line)
        if ev.get("peer_id"):
            ids[node] = ev["peer_id"]
        if ev["type"] == "message_published" and ev["ts_unix_nano"] >= killed:
            f = ev.get("fields") or {}
            published_after[(f.get("sender_id"), f.get("seq"))] = node
for node in traces:
    path = os.path.join(run, node + ".jsonl")
    got = set()
    for line in open(path):
        ev = json.loads(line)
        if ev["type"] != "message_received" or ev["ts_unix_nano"] < killed:
            continue
        f = ev.get("fields") or {}
        got.add((f.get("sender_id"), f.get("seq")))
    for key, src in published_after.items():
        if src == node:
            continue
        expected_after += 1
        src_side = "a" if src.startswith("node-a-") else "b"
        dst_side = "a" if node.startswith("node-a-") else "b"
        if src_side != dst_side:
            cross_exp += 1
        if key in got:
            received_after += 1
            if src_side != dst_side:
                cross_recv += 1
rate = (received_after / expected_after) if expected_after else 0
cross = (cross_recv / cross_exp) if cross_exp else 0
print(f"after_kill delivery={rate:.3f} ({received_after}/{expected_after}) cross={cross:.3f} ({cross_recv}/{cross_exp})")
PY
}

run_kill() {
  local run_dir="$1"
  local mode="$2"
  rm -rf "$run_dir"
  mkdir -p "$run_dir"
  chmod 777 "$run_dir"
  export RUN_DIR="$run_dir"
  export DISCOVERY=dht DHT_MODE="$mode" DURATION=28s PUBLISH_DELAY=8s PUBLISH_COUNT=0 PUBLISH_INTERVAL=300ms
  export WAIT_BOOTSTRAP_FILE=/data/bootnode.addr
  export COMPOSE_PROFILES=dht
  compose_local down --remove-orphans >/dev/null 2>&1 || true
  compose_local up -d
  sleep 12
  compose_local stop bootnode >/dev/null
  sleep 2
  local survivor
  survivor="$(tr -d '[:space:]' < "$run_dir/node-1.addr")"
  $DOCKER run --rm --network gossip-discovery-local_local \
    -v "$run_dir:/data" gossip-discovery:local \
    node --name joiner-survivor --discovery dht --dht-mode "$mode" \
    --bootstrap "$survivor" --listen /ip4/0.0.0.0/tcp/0 \
    --events /data/joiner-survivor.jsonl --publish-delay 2s \
    --publish-interval 300ms --count 0 --duration 10s &
  local boot
  boot="$(tr -d '[:space:]' < "$run_dir/bootnode.addr")"
  $DOCKER run --rm --network gossip-discovery-local_local \
    -v "$run_dir:/data" gossip-discovery:local \
    node --name joiner-dead-boot --discovery dht --dht-mode "$mode" \
    --bootstrap "$boot" --listen /ip4/0.0.0.0/tcp/0 \
    --events /data/joiner-dead-boot.jsonl --publish-delay 2s \
    --publish-interval 300ms --count 0 --duration 10s &
  wait_nodes compose_local
  wait || true
  compose_local down --remove-orphans >/dev/null 2>&1 || true
  unset COMPOSE_PROFILES
}

analyze_joiner() {
  local file="$1"
  python3 - "$file" <<'PY'
import json,sys
path=sys.argv[1]
peers=set(); rendezvous=set(); recv=0; mesh=0
try:
    fh=open(path)
except FileNotFoundError:
    print("missing")
    raise SystemExit
for line in fh:
    ev=json.loads(line)
    f=ev.get("fields") or {}
    if ev["type"]=="peer_connected" and not f.get("bootstrap"):
        peers.add(f.get("remote_peer"))
    elif ev["type"]=="peer_discovered" and f.get("source")=="rendezvous":
        rendezvous.add(f.get("remote_peer"))
    elif ev["type"]=="mesh_peer":
        mesh+=1
    elif ev["type"]=="message_received":
        recv+=1
print(f"peers={len(peers)} rendezvous={len(rendezvous)} mesh={mesh} recv={recv}")
PY
}

run_scenario() {
  local scenario="$1"
  local run="$2"
  local dir="$OUT/$scenario/run-$(printf '%02d' "$run")"
  log "scenario=$scenario run=$run"
  unset DISCOVERY DHT_MODE RENDEZVOUS_1 RENDEZVOUS_2 RENDEZVOUS_3 RENDEZVOUS_4 RENDEZVOUS_5
  unset WAIT_BOOTSTRAP_FILE DURATION PUBLISH_DELAY PUBLISH_COUNT PUBLISH_INTERVAL COMPOSE_PROFILES
  case "$scenario" in
    mdns)
      export DISCOVERY=mdns DURATION=12s PUBLISH_DELAY=3s PUBLISH_COUNT=8
      run_compose "$scenario" "$dir" compose_local node-1 node-2 node-3 node-4 node-5
      ;;
    dht-server)
      export DISCOVERY=dht DHT_MODE=server DURATION=18s PUBLISH_DELAY=8s PUBLISH_COUNT=8 WAIT_BOOTSTRAP_FILE=/data/bootnode.addr COMPOSE_PROFILES=dht
      run_compose "$scenario" "$dir" compose_local
      ;;
    dht-auto)
      export DISCOVERY=dht DHT_MODE=auto DURATION=18s PUBLISH_DELAY=8s PUBLISH_COUNT=8 WAIT_BOOTSTRAP_FILE=/data/bootnode.addr COMPOSE_PROFILES=dht
      run_compose "$scenario" "$dir" compose_local
      ;;
    both)
      export DISCOVERY=both DHT_MODE=server DURATION=16s PUBLISH_DELAY=6s PUBLISH_COUNT=8 WAIT_BOOTSTRAP_FILE=/data/bootnode.addr COMPOSE_PROFILES=dht
      run_compose "$scenario" "$dir" compose_local
      ;;
    wrong-rendezvous)
      export DISCOVERY=dht DHT_MODE=server DURATION=14s PUBLISH_DELAY=8s PUBLISH_COUNT=4 WAIT_BOOTSTRAP_FILE=/data/bootnode.addr
      export RENDEZVOUS_1=mylab/gossip-discovery/wrong-1
      export RENDEZVOUS_2=mylab/gossip-discovery/wrong-2
      export RENDEZVOUS_3=mylab/gossip-discovery/wrong-3
      export RENDEZVOUS_4=mylab/gossip-discovery/wrong-4
      export RENDEZVOUS_5=mylab/gossip-discovery/wrong-5 COMPOSE_PROFILES=dht
      run_compose "$scenario" "$dir" compose_local
      ;;
    no-bootstrap)
      export DISCOVERY=dht DHT_MODE=server DURATION=18s PUBLISH_DELAY=8s PUBLISH_COUNT=8
      run_compose "$scenario" "$dir" compose_local node-1 node-2 node-3 node-4 node-5
      ;;
    kill-bootnode)
      run_kill "$dir" server
      ;;
    kill-bootnode-auto)
      run_kill "$dir" auto
      ;;
    mdns-subnets)
      export DISCOVERY=mdns DURATION=12s PUBLISH_DELAY=3s
      run_compose "$scenario" "$dir" compose_subnets router node-a-1 node-a-2 node-a-3 node-b-1 node-b-2
      ;;
    dht-subnets)
      export DISCOVERY=dht DHT_MODE=server DURATION=28s PUBLISH_DELAY=12s WAIT_BOOTSTRAP_FILE=/data/bootnode.addr COMPOSE_PROFILES=dht
      run_compose "$scenario" "$dir" compose_subnets
      ;;
    dht-subnets-kill-bootnode)
      run_kill_subnets "$dir"
      ;;
    *)
      echo "unknown scenario $scenario" >&2
      exit 1
      ;;
  esac
  "$ROOT/bin/analyze" --dir "$dir" --json >"$dir/metrics.json" || true
}

if ! $DOCKER info >/dev/null 2>&1; then
  echo "Docker is required for compare.sh" >&2
  exit 1
fi

scenarios=(${SCENARIOS:-mdns dht-server dht-auto both wrong-rendezvous no-bootstrap kill-bootnode kill-bootnode-auto mdns-subnets dht-subnets dht-subnets-kill-bootnode})
if needs_subnet_prereqs "${scenarios[@]}"; then
  check_subnet_prereqs
fi
for scenario in "${scenarios[@]}"; do
  for run in $(seq 1 "$RUNS"); do
    run_scenario "$scenario" "$run"
  done
  echo "===== $scenario ====="
  "$ROOT/bin/analyze" --runs "$OUT/$scenario"
  if [[ "$scenario" == kill-bootnode || "$scenario" == kill-bootnode-auto ]]; then
    for run_dir in "$OUT/$scenario"/run-*; do
      echo "$(basename "$run_dir") survivor $(analyze_joiner "$run_dir/joiner-survivor.jsonl")"
      echo "$(basename "$run_dir") dead-boot $(analyze_joiner "$run_dir/joiner-dead-boot.jsonl")"
    done
  fi
  if [[ "$scenario" == dht-subnets-kill-bootnode ]]; then
    for run_dir in "$OUT/$scenario"/run-*; do
      echo "$(basename "$run_dir") $(summarize_kill_subnets "$run_dir")"
    done
  fi
done
