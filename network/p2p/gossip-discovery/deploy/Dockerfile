FROM debian:bookworm-slim

RUN apt-get update \
	&& apt-get install -y --no-install-recommends iproute2 ca-certificates \
	&& rm -rf /var/lib/apt/lists/*

COPY bin/node /usr/local/bin/node
COPY bin/bootnode /usr/local/bin/bootnode
COPY deploy/entrypoint.sh /entrypoint.sh
RUN chmod +x /entrypoint.sh /usr/local/bin/node /usr/local/bin/bootnode

ENTRYPOINT ["/entrypoint.sh"]
