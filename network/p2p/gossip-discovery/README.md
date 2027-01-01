# gossip-discovery

在同一台主机上比较 mDNS 与 Kademlia DHT 如何让 GossipSub 节点互相找到对方，并测量发现耗时、网格形成、消息投递率和单向延迟。

本实验只使用 TCP。不做 NAT 穿透、中继、QUIC，也不做多 topic 分片（后者留给后续的 `gossip-sharding` 实验）。

## 问题

1. mDNS 与 DHT 各自要多久才能让节点互相发现，最终各有多少对等节点？
2. DHT 发现依赖哪些条件（bootnode、匹配的 rendezvous、DHT 模式），缺少条件时会发生什么？
3. 发现完成之后，GossipSub mesh 要多久形成，消息投递率和延迟是多少？
4. 网络形成后关掉 bootnode 是否影响已有 mesh，新节点还能不能加入？

## 方法

节点进程通过统一的发现接口接入 mDNS 和/或 DHT。两种机制只负责把找到的 peer 交给 host 去连接；GossipSub 不关心 peer 是怎么来的。

三个名字彼此独立，并且都可以用 flag 改：

- mDNS service tag：`mylab-gossip-discovery`
- DHT rendezvous：`mylab/gossip-discovery/v1`
- GossipSub topic：`gossip-discovery/messages/v1`

DHT 使用独立协议前缀 `/mylab`，避免碰到公网 Amino DHT。节点在连上 bootstrap 之后，等到路由表非空且完成一次 refresh，再 `Advertise`。`FindPeers` 使用退避，错误只记日志，不退出进程。

每个节点把带时间戳的事件写成 JSONL：`start`、`peer_discovered`、`peer_connected`、首次 GRAFT（`mesh_peer`）、`message_published`、`message_received`。`analyze` 据此计算首次发现、全连接、mesh 就绪、投递率和延迟分位数。

`compare.sh` 在 localhost 上跑 7 个场景，每个场景 5 个节点、重复 10 次。

## 结论

本机实测（每场景 10 次，表中为中位数）。mDNS 组播在本次实验环境中可用。

| 场景 | 首次发现 (ms) | 全连接 (ms) | mesh 就绪 (ms) | 对等节点数 | 投递率 | 延迟 p50 (ms) | 延迟 p95 (ms) |
|---|---:|---:|---:|---:|---:|---:|---:|
| mDNS | 17.1 | 35.6 | 101.6 | 4 | 1.00 | 0.8 | 2.3 |
| DHT server | 23.6 | 41.0 | 101.5 | 4 | 1.00 | 0.7 | 1.4 |
| DHT auto | 71.3 | 81.6 | 101.6 | 4 | 1.00 | 0.6 | 1.3 |
| both | 22.5 | 45.0 | 101.5 | 4 | 1.00 | 0.7 | 1.3 |
| 错误 rendezvous | 24.0 | 44.1 | 101.3 | 4 | 1.00 | 0.7 | 1.3 |
| 无 bootstrap | n/a | n/a | n/a | 0 | 0.00 | n/a | n/a |
| 组网后关闭 bootnode | 24.3 | 39.2 | 101.6 | 4 | 1.00 | 0.7 | 1.4 |

解读：

- 在单机 5 节点规模下，mDNS 和 DHT server 都能在几十毫秒内完成互相发现，随后大约 100 ms 出现第一个 mesh peer。投递率都是 100%，单向延迟在 1 ms 量级。
- `--dht-mode auto` 在本机回环地址上保持 client。每个节点的路由表大小为 1（只有 bootnode），provider 记录集中在 bootnode 上。发现仍然成功，但比 server 模式慢，首次发现中位数约 71 ms。
- DHT 发现依赖可达的 bootstrap。没有 bootstrap、同时关闭 mDNS 时，10 次运行都是 0 个对等节点、投递率 0。
- 错误 rendezvous **没有**把 server 模式节点隔离开。FindPeers 找不到对方（`discovered_peers=0`），但共享同一个 bootnode 的 DHT server 会在路由表刷新时互相拨号，GossipSub 仍能组网并 100% 投递。rendezvous 只隔离“按命名空间查找”，隔离不了已经进入同一 DHT 的 server 节点。
- 关闭 bootnode 之后，已形成的 mesh 继续 100% 投递。只拿着已失效 bootnode 地址的新节点无法加入。如果新节点改用仍在线节点的 multiaddr 做 bootstrap，则可以加入、进入 mesh，并收到后续消息（10 次运行中 survivor joiner 均收到 165 条）。

## 环境

- Go：`go1.27.5 linux/amd64`（模块声明 `go 1.26.6`）
- OS / CPU：Ubuntu 24.04.5 LTS，Intel Xeon，4 核
- 依赖：`github.com/libp2p/go-libp2p v0.55.0`，`github.com/libp2p/go-libp2p-pubsub v0.20.0`，`github.com/libp2p/go-libp2p-kad-dht v0.43.1`
- 规模：每场景 5 个 gossip 节点；DHT 场景另加 1 个 bootnode；全部跑在同一台主机
- 传输：仅 TCP

## 运行

在本目录执行：

```bash
go build ./...
go vet ./...
go test ./...

./scripts/run-mdns.sh
./scripts/run-dht.sh
./scripts/compare.sh
```

单独启动：

```bash
go run ./cmd/bootnode --listen /ip4/127.0.0.1/tcp/0 --key-file /tmp/bootnode.key

go run ./cmd/node --discovery mdns --mdns-tag mylab-gossip-discovery --topic gossip-discovery/messages/v1

go run ./cmd/node --discovery dht --dht-mode server \
  --bootstrap /ip4/127.0.0.1/tcp/<port>/p2p/<peer-id> \
  --rendezvous mylab/gossip-discovery/v1 \
  --events /tmp/node-1.jsonl

go run ./cmd/analyze --dir /tmp/run-events
```

`compare.sh` 可用环境变量覆盖规模，例如 `NODES=5 RUNS=10 ./scripts/compare.sh`。

## 状态

`done`

## 参考

- 旧实现（本次为提炼重写，不是搬运）：
  - https://github.com/KyrinCode/p2p-mdns
  - https://github.com/KyrinCode/p2p-kaddht
  - https://github.com/KyrinCode/p2p-bootnode
- Rahasak： [libp2p PubSub with Golang](https://medium.com/rahasak/libp2p-pubsub-with-golang-495539e6aae1)
- Rahasak： [libp2p PubSub peer discovery with Kademlia DHT](https://medium.com/rahasak/libp2p-pubsub-peer-discovery-with-kademlia-dht-c8b131550ac7)
- [go-libp2p](https://github.com/libp2p/go-libp2p)
- [go-libp2p-pubsub](https://github.com/libp2p/go-libp2p-pubsub)
- [go-libp2p-kad-dht](https://github.com/libp2p/go-libp2p-kad-dht)
