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

每个节点把带时间戳的事件写成 JSONL：`start`、`peer_discovered`、`peer_connected`、首次 GRAFT（`mesh_peer`）、`message_published`、`message_received`。连接来源记为 `mdns`、`rendezvous`、`dht-routing` 或 `bootstrap`；入站连接额外标记 `inbound`。`analyze` 据此计算首次发现、全连接、mesh 就绪、按来源拆开的发现/连接数、投递率和延迟分位数。

`compare.sh` 在 localhost 上跑 7 个场景，每个场景 5 个节点、重复 10 次。

## 结论

本机实测（每场景 10 次，表中为中位数）。mDNS 组播在本次实验环境中可用。

| 场景 | 首次连接 (ms) | 全连接 (ms) | 首次 rendezvous 发现 (ms) | rendezvous 发现节点数 | 总对等节点数 | mesh 就绪 (ms) | 首次连接后到 mesh (ms) | 投递率 | 延迟 p50 (ms) | 延迟 p95 (ms) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| mDNS | 14.8 | 30.9 | n/a | 0 | 4 | 100.9 | 84.6 | 1.00 | 0.7 | 1.6 |
| DHT server | 20.3 | 33.9 | 68.5 | 4 | 4 | 101.5 | 77.2 | 1.00 | 0.6 | 1.1 |
| DHT auto | 66.9 | 77.8 | 65.4 | 4 | 4 | 101.1 | 32.2 | 1.00 | 0.6 | 1.3 |
| both | 19.3 | 40.9 | 77.5 | 4 | 4 | 101.4 | 77.9 | 1.00 | 0.6 | 1.2 |
| 错误 rendezvous | 20.4 | 32.8 | n/a | 0 | 4 | 101.2 | 78.3 | 1.00 | 0.6 | 1.2 |
| 无 bootstrap | n/a | n/a | n/a | 0 | 0 | n/a | n/a | 0.00 | n/a | n/a |
| 组网后关闭 bootnode | 20.3 | 33.1 | 67.4 | 5 | 4 | 101.3 | 78.9 | 1.00 | 0.6 | 1.3 |

连接来源（10 次合计，不含 bootstrap 连接）：

| 场景 | mdns | rendezvous | dht-routing |
|---|---:|---:|---:|
| mDNS | 200 | 0 | 0 |
| DHT server | 0 | 0 | 200 |
| DHT auto | 0 | 101 | 99 |
| both | 200 | 0 | 0 |
| 错误 rendezvous | 0 | 0 | 200 |
| 无 bootstrap | 0 | 0 | 0 |
| 组网后关闭 bootnode | 0 | 0 | 250 |

解读：

- 各场景的 mesh 就绪时间都在约 101 ms，这来自 go-libp2p-pubsub 的 `GossipSubHeartbeatInitialDelay`（默认 100 ms），不是发现机制本身的耗时。从首次连接到 mesh 就绪，DHT server / 错误 rendezvous 大约再等 77–78 ms；DHT auto 因为首次连接更晚，这段间隔中位数只有 32 ms。
- 在单机 5 节点规模下，mDNS 首次发现中位数约 2 ms，连接全部来自 `mdns`。投递率都是 100%，单向延迟在 1 ms 量级。
- DHT server 的首次连接中位数约 20 ms，但这些连接全部记为 `dht-routing`：kad-dht 在路由表刷新和查询时就会拨号。rendezvous `FindPeers` 更晚，首次发现中位数约 68 ms，最终仍能找到其余 4 个节点。
- `--dht-mode auto` 在本机回环地址上保持 client。每个节点的路由表大小为 1（只有 bootnode），provider 记录集中在 bootnode 上。client 不会像 server 那样靠路由表刷新把所有人连上，因此大约一半连接来自 `rendezvous`，首次连接也更慢（约 67 ms）。
- DHT 发现依赖可达的 bootstrap。没有 bootstrap、同时关闭 mDNS 时，10 次运行都是 0 个对等节点、投递率 0。
- 错误 rendezvous 的 rendezvous 发现节点数是 0，但总对等节点数仍是 4，连接全部来自 `dht-routing`，投递率仍是 100%。**在 DHT server 网络里，GossipSub 连通并不依赖 rendezvous。** rendezvous 只决定“按命名空间查找”能否找到对方；共享同一个 bootnode 的 server 节点会在 DHT 路由过程中互相连接。
- `both` 场景里 mDNS 先完成发现和连接，因此连接来源记为 `mdns`；rendezvous 随后仍能找到其余 4 个节点。
- 关闭 bootnode 之后，已形成的 mesh 继续 100% 投递。只拿着已失效 bootnode 地址的新节点无法加入。如果新节点改用仍在线节点的 multiaddr 做 bootstrap，则可以加入、进入 mesh，并收到后续消息（10 次运行中 survivor joiner 均收到 165 条）。关闭 bootnode 场景里 rendezvous 发现节点数变成 5，是因为原节点后来又发现了这个新加入者。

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
