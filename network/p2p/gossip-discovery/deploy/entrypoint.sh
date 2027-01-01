#!/bin/sh
set -eu

if [ -n "${ROUTE_DEST:-}" ] && [ -n "${ROUTE_VIA:-}" ]; then
	ip route replace "$ROUTE_DEST" via "$ROUTE_VIA"
fi

if [ "${1:-}" = "node" ] && [ "$#" -eq 1 ] && [ -n "${NODE_NAME:-}" ]; then
	if [ -n "${WAIT_BOOTSTRAP_FILE:-}" ]; then
		i=0
		while [ ! -s "$WAIT_BOOTSTRAP_FILE" ]; do
			i=$((i + 1))
			if [ "$i" -gt 150 ]; then
				echo "timed out waiting for $WAIT_BOOTSTRAP_FILE" >&2
				exit 1
			fi
			sleep 0.1
		done
		bootstrap=$(tr -d ' \n' < "$WAIT_BOOTSTRAP_FILE")
		set -- --bootstrap "$bootstrap"
	else
		set --
	fi
	exec node --name "$NODE_NAME" --events "/data/${NODE_NAME}.jsonl" --addr-file "/data/${NODE_NAME}.addr" \
		--discovery "${DISCOVERY:-dht}" --dht-mode "${DHT_MODE:-server}" \
		--rendezvous "${RENDEZVOUS:-mylab/gossip-discovery/v1}" \
		--publish-delay "${PUBLISH_DELAY:-8s}" --publish-interval "${PUBLISH_INTERVAL:-200ms}" \
		--count "${PUBLISH_COUNT:-8}" --duration "${DURATION:-18s}" "$@"
fi

if [ "${1:-}" = "node" ] && [ -n "${WAIT_BOOTSTRAP_FILE:-}" ]; then
	i=0
	while [ ! -s "$WAIT_BOOTSTRAP_FILE" ]; do
		i=$((i + 1))
		if [ "$i" -gt 150 ]; then
			echo "timed out waiting for $WAIT_BOOTSTRAP_FILE" >&2
			exit 1
		fi
		sleep 0.1
	done
	shift
	bootstrap=$(tr -d ' \n' < "$WAIT_BOOTSTRAP_FILE")
	exec node --bootstrap "$bootstrap" "$@"
fi

exec "$@"
