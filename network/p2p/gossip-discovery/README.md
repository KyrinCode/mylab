# gossip-discovery

比较 mDNS 与 Kademlia DHT 如何让 GossipSub 节点互相找到对方，并测量发现耗时、首次 GRAFT、mesh 大小、消息投递率和单向延迟。实验覆盖同一 Docker bridge、两个隔离子网，以及组网后关闭 bootnode 再让新节点加入。

本实验只使用 TCP。网络损伤、超过 GossipSub 度数 D 的规模扫描、NAT 穿透、中继和 QUIC 都不在本次范围内；规模扫描留给后续的 `gossip-sharding` 实验。

## 问题

1. mDNS 与 DHT 各自要多久才能让节点互相发现，最终各有多少对等节点？
2. DHT 发现依赖哪些条件（bootnode、匹配的 rendezvous、DHT 模式），缺少条件时会发生什么？
3. 发现完成之后，每个节点第一次 GRAFT 要多久，运行结束时 topic mesh 里有多少对等节点，消息投递率和延迟是多少？
4. 节点分到两个 bridge 子网时，mDNS 与 DHT 分别能发现哪些对等节点，跨子网消息能否送达？
5. 网络形成后关掉 bootnode 是否影响已有 mesh；`--dht-mode auto` 与 server 模式下，新节点还能不能靠 rendezvous 找到其余节点？

## 方法

节点进程把 mDNS 和/或 DHT 找到的 peer 交给 host 去连接；GossipSub 不关心 peer 是怎么来的。

三个名字固定：

- mDNS service tag：`mylab-gossip-discovery`
- DHT rendezvous：`mylab/gossip-discovery/v1`
- GossipSub topic：`gossip-discovery/messages/v1`

DHT 使用独立协议前缀 `/mylab`，避免碰到公网 Amino DHT。节点在连上 bootstrap 之后，等到路由表非空且完成一次 refresh，再 `Advertise`。`FindPeers` 使用退避。同一 peer 的同一种发现源只记第一次。

每个节点把带时间戳的事件写成 JSONL：`start`、`peer_discovered`、`peer_connected`、`first_graft`、`mesh_peer`、`message_published`、`message_received`、`stop`。每条连接都记录方向 `inbound` 或 `outbound`。本地还没有发现记录时，入站连接记为 `unknown`；分析器再用对端自己的出站连接来源回填。出站连接如果既不是 bootstrap，也没有本地发现记录，并且节点启用了 DHT，则记为 `dht-routing`。

### 时间基准

- **节点时间**：从该节点自己的 `start` 事件起算。
- **集群时间**：从本次运行里第一个节点的 `start` 起算。表中的发现、连接、全连接和首次 GRAFT 都用集群时间。
- **启动错开** `launch_stagger_ms`：最后一个节点的 `start` 减去第一个节点的 `start`。`compare.sh` 用 `docker compose up -d` 同时拉起容器，这个值是容器实际启动完成的时间差，不是脚本里的顺序等待。

### 指标

| 名称 | 定义 |
|---|---|
| `time_to_first_mdns_discovery_ms` | 任一节点第一次记录到 `source=mdns` 的 `peer_discovered` |
| `time_to_first_rendezvous_discovery_ms` | 任一节点第一次记录到 `source=rendezvous` 的 `peer_discovered` |
| `time_to_first_connection_ms` | 任一节点第一次连上另一个实验节点。bootstrap 连接不计入 |
| `time_to_full_connectivity_ms` | 每个节点都连上其余全部实验节点的时刻。有节点未连全时记为缺失 |
| `time_to_first_graft_ms` | 每个节点都出现第一次 GRAFT 的时刻。这只说明 mesh 开始形成，不代表 mesh 已经覆盖全部节点 |
| `mesh_size` | 运行结束前，各节点 topic mesh 对等节点数的平均值 |
| `time_from_first_connection_to_first_graft_ms` | 各节点从自己的首次连接到自己的首次 GRAFT，再取中位数 |

发现按 peer 去重。`both` 场景另外记录每个 peer 第一次被哪种发现源看到。某个指标的中位数如果不是来自全部 10 次运行，表中写明 `n/N`。

每个场景 5 个 gossip 节点，重复 10 次。表中给出中位数，以及 p90 和最小–最大。

`compare.sh` 用一份 `deploy/compose.yml` 跑全部场景，靠 Compose profile 选择同一 bridge 或双子集。多子网里 `node-a-*` 在 subnet A，`node-b-*` 在 subnet B。单独的 `router` 容器同时接入两个网络，只做 IP 转发。各子网节点把另一侧网段的路由指向这个 router。bootnode 也同时接入两个网络，但只作为 DHT 引导节点。关掉 bootnode 不会拆掉跨子网路由。mDNS 组播仍停在各自的 bridge 里。

## 结论

Docker bridge 上实测。除特别说明外，每个场景 10 次；括号内依次为 p90、最小–最大。时间单位是毫秒。

### 同一 bridge

| 场景 | 启动错开 | 首次 mDNS 发现 | 首次 rendezvous 发现 | 首次连接 | 全连接 | 首次 GRAFT | 首次连接后到首次 GRAFT | 投递率 | 对等节点数 | mesh 大小 |
|---|---|---|---|---|---|---|---|---|---|---|
| mDNS | 38.97 (48.51; 27.35–48.88) | 16.29 (22.36; 4.02–26.07) | 缺失 | 24.13 (37.79; 13.35–39.49) | 61.97 (66.74; 55.18–66.74)，7/10 | 102.05 (104.73; 101.15–117.66) | 67.65 (84.51; 47.63–86.04) | 1.00 | 4.00 (4.00; 3.60–4.00) | 4.00 (4.00; 3.60–4.00) |
| DHT server | 46.37 (101.47; 29.13–123.89) | 缺失 | 85.45 (130.03; 67.14–134.79) | 38.63 (67.22; 18.81–72.73) | 81.10 (154.40; 48.59–166.39) | 102.95 (187.61; 101.02–188.36) | 57.51 (61.88; 29.62–73.37) | 1.00 | 4 | 4 |
| DHT auto | 73.46 (94.11; 38.21–95.45) | 缺失 | 76.71 (89.61; 67.33–107.89) | 81.78 (94.59; 71.59–109.88) | 141.70 (153.38; 104.93–163.45) | 156.91 (177.17; 114.31–179.34) | 16.58 (26.83; 8.49–30.33) | 1.00 | 4 | 4 |
| both | 46.16 (90.93; 29.20–112.79) | 7.76 (15.14; 2.93–20.16) | 73.66 (91.11; 21.39–94.32) | 18.06 (27.38; 9.10–31.18) | 78.38 (116.63; 62.57–132.65) | 101.85 (159.04; 101.07–168.69) | 61.27 (76.56; 43.08–77.99) | 1.00 | 4 | 4 |
| 错误 rendezvous | 53.67 (93.33; 32.24–96.89) | 缺失 | 缺失 | 31.50 (72.23; 24.05–73.46) | 77.34 (112.36; 55.80–119.07) | 101.92 (158.83; 101.23–172.24) | 56.31 (69.93; 27.29–74.38) | 1.00 | 4 | 4 |
| 无 bootstrap | 35.29 (40.29; 18.48–41.84) | 缺失 | 缺失 | 缺失 | 缺失 | 缺失 | 缺失 | 0.00 | 0 | 0 |
| 关闭 bootnode，server | 64.86 (91.78; 35.55–101.31) | 缺失 | 80.49 (114.42; 65.72–132.01) | 33.77 (55.71; 16.61–83.51) | 90.98 (113.75; 57.74–115.11) | 102.00 (144.68; 101.11–172.08) | 54.73 (76.75; 17.54–77.28) | 1.00 | 4 | 5 |
| 关闭 bootnode，auto | 45.64 (88.74; 36.94–90.81) | 缺失 | 69.56 (81.07; 64.65–82.46) | 72.78 (83.02; 66.89–84.85) | 110.34 (151.07; 100.60–155.29) | 130.25 (173.75; 109.65–180.29) | 17.49 (29.16; 10.00–33.49) | 1.00 | 4 | 4.20 |

关闭 bootnode 的两个场景里，原节点的 mesh 大小包含后来加入的新节点，所以 server 模式是 5，auto 模式是 4.20。对等节点数仍只统计原有 5 个节点之间的连接。

延迟（各次运行的分位数，再对 10 次取中位数）：

| 场景 | p50 | p95 | p99 |
|---|---|---|---|
| mDNS | 0.65 (0.74; 0.56–0.99) | 1.17 (1.51; 1.03–1.81) | 1.63 (2.12; 1.31–2.38) |
| DHT server | 0.78 (1.19; 0.62–1.29) | 1.37 (2.07; 1.05–2.38) | 1.83 (2.81; 1.22–3.71) |
| DHT auto | 0.83 (1.26; 0.71–1.26) | 1.43 (2.35; 1.25–3.27) | 2.08 (4.47; 1.59–5.95) |
| both | 0.70 (0.79; 0.60–0.91) | 1.25 (1.69; 1.03–2.12) | 1.68 (2.48; 1.35–2.91) |
| 错误 rendezvous | 0.76 (0.91; 0.57–0.97) | 1.39 (1.46; 0.88–1.56) | 1.64 (2.67; 1.03–2.89) |
| 无 bootstrap | 缺失 | 缺失 | 缺失 |

连接来源（10 次合计，不含 bootstrap）。入站连接已经按对端的出站记录回填：

| 场景 | 方向 | mdns | rendezvous | dht-routing | unknown |
|---|---|---:|---:|---:|---:|
| mDNS | outbound | 108 | 0 | 0 | 0 |
| mDNS | inbound | 86 | 0 | 0 | 0 |
| DHT server | outbound | 0 | 0 | 100 | 0 |
| DHT server | inbound | 0 | 0 | 100 | 0 |
| DHT auto | outbound | 0 | 100 | 0 | 0 |
| DHT auto | inbound | 0 | 100 | 0 | 0 |
| both | outbound | 122 | 0 | 0 | 0 |
| both | inbound | 78 | 0 | 0 | 0 |
| 错误 rendezvous | outbound | 0 | 0 | 103 | 0 |
| 错误 rendezvous | inbound | 0 | 0 | 97 | 0 |
| 无 bootstrap | outbound | 0 | 0 | 0 | 0 |
| 无 bootstrap | inbound | 0 | 0 | 0 | 0 |
| 关闭 bootnode，server | outbound | 0 | 0 | 101 | 0 |
| 关闭 bootnode，server | inbound | 0 | 0 | 99 | 0 |
| 关闭 bootnode，auto | outbound | 0 | 100 | 0 | 0 |
| 关闭 bootnode，auto | inbound | 0 | 100 | 0 | 0 |

`both` 场景里，每个 peer 的第一次发现全部来自 mDNS：10 次合计 200 次，rendezvous 作为首次发现源的次数是 0。rendezvous 随后仍找到了其余 4 个节点。

### 两个子网

subnet A 放 3 个节点，subnet B 放 2 个节点。A 侧同子网对等节点数应为 2，B 侧应为 1。全连通时，A 侧跨子网对等节点数应为 2，B 侧应为 3。

| 场景 | 首次 mDNS 发现 | 首次 rendezvous 发现 | 首次连接 | 全连接 | 首次 GRAFT | A 同子网 | A 跨子网 | B 同子网 | B 跨子网 | 投递率 | 跨子网投递率 | mesh 大小 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| mDNS 双子集 | 20.63 (26.48; 4.72–29.85) | 缺失 | 30.91 (38.54; 14.08–38.94) | 缺失 | 109.00 (132.29; 101.76–141.83) | 2.00 (2.00; 1.00–2.00) | 0 | 1 | 0 | 0.40 | 0.00 | 1.60 (1.60; 1.20–1.60) |
| DHT 双子集 | 缺失 | 80.87 (97.19; 35.47–127.58) | 34.24 (46.71; 19.95–70.35) | 75.54 (106.84; 66.78–117.46) | 101.52 (133.40; 100.86–157.94) | 2 | 2 | 1 | 3 | 1.00 | 1.00 | 4 |
| DHT 双子集，关闭 bootnode | 缺失 | 72.71 (86.74; 63.59–90.11) | 28.23 (34.52; 18.50–43.09) | 59.89 (83.82; 53.40–5157.54) | 101.22 (101.41; 100.86–101.78) | 2 | 2 | 1 | 3 | 1.00 | 1.00 | 4 |

mDNS 双子集虽然每个节点都出现了首次 GRAFT，但 mesh 大小中位数只有 1.60，B 侧节点的 mesh 只有 1 个对等节点。这不是全网 mesh。

关闭 bootnode 的双子集场景里，节点持续发布消息。bootnode 在启动后约 14 s 被停掉。停掉之后的消息，10 次都全部送达，跨子网投递率也是 1.00。router 在整个过程中保持运行。

### 关闭 bootnode 后的新节点

原有 5 个节点先组网，然后停掉 bootnode，再启动两个新节点。一个只拿已停止 bootnode 的地址，一个拿仍在线的 `node-1` 地址。`rendezvous 发现数` 来自新节点自己的事件文件，统计它找到了多少个原节点。`原节点连上新节点` 统计有多少个原节点连上了这个新节点。下表是 10 次运行的中位数，以及最小–最大。

| 模式 | 新节点 | 非 bootstrap 对等节点 | rendezvous 发现数 | 原节点连上新节点 | mesh 大小 | 收到消息 |
|---|---|---|---|---|---|---|
| server | 存活节点引导 | 4 | 5 | 5 | 5 | 165 (164–165) |
| server | 已停止 bootnode 引导 | 0 | 0 | 0 | 0 | 0 |
| auto | 存活节点引导 | 0 | 0 | 1 | 1 | 165 |
| auto | 已停止 bootnode 引导 | 0 | 0 | 0 | 0 | 0 |

解读：

- 首次 GRAFT 大多落在约 101 ms。这段时间来自 go-libp2p-pubsub 的 `GossipSubHeartbeatInitialDelay`（默认 100 ms）。DHT auto 的首次连接更晚，所以“首次连接后到首次 GRAFT”的中位数只有约 18 ms。
- 同一 bridge 上，mDNS 首次发现中位数约 16 ms，首次连接约 24 ms。10 次里有 7 次达到全连接。第 2、5、9 次都有一对节点同时向对方拨号，日志失败原因是 TLS 握手冲突：等待 ServerHello 时收到了对方的 ClientHello。这对节点因此都只连上另外 3 个节点，mesh 大小也降到 3。GossipSub 仍通过已连接的节点把消息转到了全部节点，投递率仍是 1.00。mDNS 场景的连接来源全部是 `mdns`，没有 `dht-routing`。
- DHT server 的首次连接中位数约 39 ms，早于 rendezvous 首次发现（约 85 ms）。这些连接全部记为 `dht-routing`：kad-dht 在路由表刷新和查询时就会拨号。rendezvous 最终仍找到其余 4 个节点。
- `--dht-mode auto` 在容器网段上保持 client。首次连接中位数约 82 ms，和 rendezvous 首次发现几乎同时。回填之后，10 次运行的连接全部来自 `rendezvous`，入站和出站都是 100 条。
- 错误 rendezvous 的 rendezvous 发现数是 0，首次 rendezvous 发现为缺失，总对等节点数仍是 4，连接全部来自 `dht-routing`，投递率仍是 1.00。
- 没有 bootstrap、同时关闭 mDNS 时，10 次都是 0 个对等节点，投递率 0。
- 两个子网里，mDNS 只找到同子网节点：A 侧跨子网对等节点数是 0，B 侧也是 0，跨子网投递率是 0，总投递率 0.40。DHT 经独立 router 转发后，A 侧同子网 2、跨子网 2，B 侧同子网 1、跨子网 3，跨子网投递率 1.00。关闭 bootnode 的双子集场景里，全连接时间最大值约 5.2 s，是第 4 次直到约 5.2 s 才连上最后一个节点；这次最终仍是 4 个对等节点。mesh 形成后再停掉 bootnode，跨子网投递仍然保持 1.00。
- 关闭 bootnode 之后，已形成的 mesh 继续以 1.00 投递。只拿着已失效 bootnode 地址的新节点，server 和 auto 都无法加入。
- server 模式下，改用存活节点地址的新节点自己通过 rendezvous 找到了 5 个原节点，非 bootstrap 对等节点数为 4。5 个原节点也都连上了这个新节点。收到消息的中位数是 165，最小 164。
- auto 模式下，用存活节点引导的新节点 rendezvous 发现数是 0，非 bootstrap 对等节点数也是 0。只有 1 个原节点连上了它。它仍然进入了 mesh，并收到 165 条消息，因为 bootstrap 连接把它直接接到了一个还在 mesh 里的节点。

## 环境

- Go：`go1.27.5 linux/amd64`（模块声明 `go 1.26.6`）
- OS / CPU：Ubuntu 24.04.5 LTS，Intel Xeon，4 核
- 内核：`Linux 6.12.120+`
- Docker：`29.1.3`，Compose `2.40.3`
- 依赖：`github.com/libp2p/go-libp2p v0.55.0`，`github.com/libp2p/go-libp2p-pubsub v0.20.0`，`github.com/libp2p/go-libp2p-kad-dht v0.43.1`
- 规模：每场景 5 个 gossip 节点；DHT 场景另加 1 个 bootnode
- 传输：仅 TCP
- 多子网：subnet A `172.28.0.0/16`，subnet B `172.29.0.0/16`。router 地址 `172.28.0.253` 与 `172.29.0.253`，并设置 `net.ipv4.ip_forward=1`。bootnode 地址 `172.28.0.254` 与 `172.29.0.254`，不开启转发。
- 本次实测前，主机上 `net.bridge.bridge-nf-call-iptables=0`，且 `iptables-legacy` 的 FORWARD 策略为 ACCEPT。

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

`compare.sh` 需要 Docker。可用环境变量覆盖次数和场景，例如 `RUNS=10 ./scripts/compare.sh`，或 `SCENARIOS="mdns dht-subnets" RUNS=1 ./scripts/compare.sh`。

双子集场景还要求主机允许跨容器网络转发。需要同时满足：

- `net.bridge.bridge-nf-call-iptables=0`。这个值为 1 时，bridge 上的帧会再经过 iptables。跨子网数据包的目的地址不在当前 bridge 上，转发前就会被丢掉，router 收不到这些包。
- 如果系统里同时存在 `iptables-legacy`，它的 FORWARD 策略需要是 ACCEPT。本次环境里 Docker 使用 nftables，但 legacy 表的 FORWARD 默认是 DROP；bridge netfilter 打开时，容器之间的 TCP 会因此超时。

查看当前值：

```bash
cat /proc/sys/net/bridge/bridge-nf-call-iptables
sudo iptables-legacy -L FORWARD -n | head -n 1
```

应用：

```bash
sudo sysctl -w net.bridge.bridge-nf-call-iptables=0
sudo iptables-legacy -P FORWARD ACCEPT
```

恢复到常见的默认值：

```bash
sudo sysctl -w net.bridge.bridge-nf-call-iptables=1
sudo iptables-legacy -P FORWARD DROP
```

恢复前先记下原来的值。`compare.sh` 在跑双子集场景前会检查这两项；不满足就退出并打印原因。只有显式设置 `APPLY_HOST_NET=1` 时，脚本才会自己改这两项。

单独启动：

```bash
go run ./cmd/bootnode --listen /ip4/127.0.0.1/tcp/0 --key-file /tmp/bootnode.key

go run ./cmd/node --discovery mdns

go run ./cmd/node --discovery dht --dht-mode server \
  --bootstrap /ip4/127.0.0.1/tcp/<port>/p2p/<peer-id> \
  --rendezvous mylab/gossip-discovery/v1 \
  --events /tmp/node-1.jsonl

go run ./cmd/analyze --dir /tmp/run-events
```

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
