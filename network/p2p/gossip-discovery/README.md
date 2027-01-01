# gossip-discovery

比较 mDNS 与 Kademlia DHT 如何让 GossipSub 节点互相找到对方，并测量发现耗时、网格形成、消息投递率和单向延迟。实验覆盖同一 Docker bridge、两个隔离子网，以及组网后关闭 bootnode 再让新节点加入。

本实验只使用 TCP。网络损伤、超过 GossipSub 度数 D 的规模扫描、NAT 穿透、中继和 QUIC 都不在本次范围内；规模扫描留给后续的 `gossip-sharding` 实验。

## 问题

1. mDNS 与 DHT 各自要多久才能让节点互相发现，最终各有多少对等节点？
2. DHT 发现依赖哪些条件（bootnode、匹配的 rendezvous、DHT 模式），缺少条件时会发生什么？
3. 发现完成之后，GossipSub mesh 要多久形成，消息投递率和延迟是多少？
4. 节点分到两个 bridge 子网时，mDNS 与 DHT 分别能发现哪些对等节点，跨子网消息能否送达？
5. 网络形成后关掉 bootnode 是否影响已有 mesh；`--dht-mode auto` 与 server 模式下，新节点还能不能靠 rendezvous 找到其余节点？

## 方法

节点进程通过统一的发现接口接入 mDNS 和/或 DHT。两种机制只负责把找到的 peer 交给 host 去连接；GossipSub 不关心 peer 是怎么来的。

三个名字彼此独立，并且都可以用 flag 改：

- mDNS service tag：`mylab-gossip-discovery`
- DHT rendezvous：`mylab/gossip-discovery/v1`
- GossipSub topic：`gossip-discovery/messages/v1`

DHT 使用独立协议前缀 `/mylab`，避免碰到公网 Amino DHT。节点在连上 bootstrap 之后，等到路由表非空且完成一次 refresh，再 `Advertise`。`FindPeers` 使用退避，错误只记日志，不退出进程。

每个节点把带时间戳的事件写成 JSONL：`start`、`peer_discovered`、`peer_connected`、首次 GRAFT（`mesh_peer`）、`message_published`、`message_received`。连接来源记为 `mdns`、`rendezvous`、`dht-routing` 或 `bootstrap`；入站连接额外标记 `inbound`。

### 时间基准

- **节点时间**：从该节点自己的 `start` 事件起算。
- **集群时间**：从本次运行里第一个节点的 `start` 起算。表中的发现、连接、全连接和 mesh 就绪都用集群时间。
- **启动错开** `launch_stagger_ms`：最后一个节点的 `start` 减去第一个节点的 `start`。节点是依次拉起的，所以这个值单独记录，不并进发现耗时。

### 指标

| 名称 | 定义 |
|---|---|
| `time_to_first_mdns_discovery_ms` | 任一节点第一次记录到 `source=mdns` 的 `peer_discovered` |
| `time_to_first_rendezvous_discovery_ms` | 任一节点第一次记录到 `source=rendezvous` 的 `peer_discovered` |
| `time_to_first_connection_ms` | 任一节点第一次连上另一个实验节点。bootstrap 连接不计入 |
| `time_to_full_connectivity_ms` | 每个节点都连上其余全部实验节点的时刻。有节点未连全时记为缺失 |
| `time_to_mesh_ready_ms` | 每个节点都出现第一次 GRAFT 的时刻 |
| `time_from_first_connection_to_mesh_ready_ms` | 各节点从自己的首次连接到自己的首次 GRAFT，再取中位数 |

发现时间和连接时间分开计算。错误 rendezvous 场景里 rendezvous 发现数为 0 时，首次 rendezvous 发现记为缺失。

`both` 场景另外记录每个 peer 第一次被哪种发现源看到。

每个场景 5 个 gossip 节点，重复 10 次。表中给出 10 次运行的中位数，以及 p90 和最小–最大。

`compare.sh` 用 Docker Compose 跑这些场景。同一 bridge 的场景使用 `deploy/compose.local.yml`。多子网场景使用 `deploy/compose.subnets.yml`：`node-a-*` 在 subnet A，`node-b-*` 在 subnet B。单独的 `router` 容器同时接入两个网络，只做 IP 转发。各子网节点把另一侧网段的路由指向这个 router。bootnode 也同时接入两个网络，但只作为 DHT 引导节点，不转发数据包。这样关掉 bootnode 不会拆掉跨子网路由。bootnode 放在两个子网上，是为了让两侧都能直接拨到引导地址。mDNS 组播仍停在各自的 bridge 里。

## 结论

Docker bridge 上实测。除特别说明外，每个场景 10 次；括号内依次为 p90、最小–最大。时间单位是毫秒。

### 同一 bridge

| 场景 | 启动错开 | 首次 mDNS 发现 | 首次 rendezvous 发现 | 首次连接 | 全连接 | mesh 就绪 | 首次连接后到 mesh | 投递率 | 对等节点数 |
|---|---|---|---|---|---|---|---|---|---|
| mDNS | 33.00 (49.67; 22.89–56.42) | 7.88 (19.15; 3.46–24.76) | 缺失 | 19.48 (32.25; 14.00–34.93) | 59.00 (70.10; 46.01–70.10)，9/10 次连全 | 101.84 (102.35; 101.46–102.61) | 73.25 (82.19; 61.39–83.24) | 1.00 | 4.00 (4.00; 3.60–4.00) |
| DHT server | 50.48 (94.02; 20.32–100.59) | 缺失 | 73.59 (81.89; 65.27–82.12) | 21.93 (36.32; 18.13–41.40) | 73.80 (111.87; 47.25–127.08) | 102.14 (174.59; 100.93–177.37) | 65.00 (78.44; 35.04–80.76) | 1.00 | 4 |
| DHT auto | 46.16 (89.48; 33.30–94.06) | 缺失 | 70.82 (77.72; 62.66–84.15) | 72.79 (79.54; 64.44–86.07) | 108.82 (152.76; 93.98–158.89) | 113.57 (189.93; 101.87–196.51) | 19.20 (34.07; 10.20–34.90) | 1.00 | 4 |
| both | 52.01 (101.77; 34.00–104.36) | 9.27 (60.54; 3.44–66.04) | 76.18 (89.38; 61.37–131.58) | 15.24 (65.21; 10.44–71.21) | 74.51 (126.19; 59.98–129.54) | 101.93 (167.84; 101.11–168.31) | 55.43 (65.07; 29.07–73.60) | 1.00 | 4 |
| 错误 rendezvous | 39.22 (103.01; 24.01–104.55) | 缺失 | 缺失 | 28.58 (87.40; 17.25–90.22) | 63.61 (119.19; 41.06–123.40) | 101.52 (173.42; 100.77–175.81) | 61.13 (70.80; 10.59–75.59) | 1.00 | 4 |
| 无 bootstrap | 25.71 (28.73; 18.51–35.74) | 缺失 | 缺失 | 缺失 | 缺失 | 缺失 | 缺失 | 0.00 | 0 |
| 关闭 bootnode，server | 36.08 (93.14; 27.44–96.89) | 缺失 | 70.04 (120.37; 61.58–123.50) | 20.55 (70.49; 13.42–74.10) | 59.35 (107.73; 50.57–114.43) | 101.84 (161.52; 100.73–163.38) | 56.88 (74.21; 26.47–77.37) | 1.00 | 4 |
| 关闭 bootnode，auto | 85.05 (94.36; 29.09–99.30) | 缺失 | 69.26 (86.04; 58.98–118.25) | 71.08 (88.12; 60.67–120.37) | 112.86 (153.48; 90.16–156.16) | 128.81 (186.76; 100.85–191.60) | 18.58 (34.75; 13.10–35.34) | 1.00 | 4 |

延迟（各次运行的分位数，再对 10 次取中位数）：

| 场景 | p50 | p95 | p99 |
|---|---|---|---|
| mDNS | 0.70 (0.75; 0.65–1.00) | 1.22 (1.33; 1.11–1.59) | 1.51 (1.75; 1.33–1.80) |
| DHT server | 0.66 (0.80; 0.57–0.81) | 1.12 (1.43; 0.89–1.51) | 1.69 (2.58; 1.09–2.71) |
| DHT auto | 0.66 (0.72; 0.58–0.72) | 1.12 (1.22; 0.92–1.48) | 1.31 (1.72; 1.10–1.77) |
| both | 0.64 (0.84; 0.57–0.90) | 1.17 (1.40; 1.04–2.01) | 1.75 (2.26; 1.12–2.43) |
| 错误 rendezvous | 0.64 (0.71; 0.52–0.71) | 1.11 (1.34; 1.02–1.57) | 1.43 (1.99; 1.16–2.80) |
| 无 bootstrap | 缺失 | 缺失 | 缺失 |

连接来源（10 次合计，不含 bootstrap）：

| 场景 | mdns | rendezvous | dht-routing |
|---|---:|---:|---:|
| mDNS | 194 | 0 | 4 |
| DHT server | 0 | 0 | 200 |
| DHT auto | 0 | 100 | 100 |
| both | 200 | 0 | 0 |
| 错误 rendezvous | 0 | 0 | 200 |
| 无 bootstrap | 0 | 0 | 0 |
| 关闭 bootnode，server | 0 | 0 | 200 |
| 关闭 bootnode，auto | 0 | 101 | 99 |

`both` 场景里，每个 peer 的第一次发现全部来自 mDNS：10 次合计 200 次，rendezvous 作为首次发现源的次数是 0。rendezvous 随后仍找到了其余 4 个节点。

### 两个子网

subnet A 放 3 个节点，subnet B 放 2 个节点。A 侧节点的同子网对等节点数应为 2，B 侧应为 1；跨子网对等节点数在全连通时应为另一侧的节点数。

| 场景 | 首次 mDNS 发现 | 首次 rendezvous 发现 | 首次连接 | 全连接 | 对等节点数 | 同子网对等节点 | 跨子网对等节点 | 投递率 | 跨子网投递率 |
|---|---|---|---|---|---|---|---|---|---|
| mDNS 双子集 | 9.81 (23.82; 3.23–28.99) | 缺失 | 21.02 (33.32; 12.39–37.62) | 缺失 | 1.60 | 2.00 (2.00; 1.00–2.00) | 0 | 0.40 | 0.00 |
| DHT 双子集 | 缺失 | 81.87 (92.14; 72.59–118.73) | 34.51 (40.33; 16.41–66.51) | 65.76 (96.58; 55.73–112.48) | 4 | 2 | 2 | 1.00 | 1.00 |
| DHT 双子集，关闭 bootnode | 缺失 | 73.56 (83.45; 59.25–86.71) | 26.42 (39.05; 15.76–39.13) | 65.57 (5116.00; 50.97–5133.13) | 4 | 2 | 2 | 1.00 | 1.00 |

mDNS 双子集的 mesh 就绪中位数是 107.50 ms（127.48; 102.68–127.48），延迟 p50 / p95 / p99 中位数为 0.42 / 0.80 / 1.01 ms。DHT 双子集的 mesh 就绪中位数是 101.53 ms（104.57; 100.53–156.39），延迟为 0.52 / 0.88 / 1.15 ms。

关闭 bootnode 的双子集场景里，节点持续发布消息。bootnode 在启动后约 14 s 被停掉，此时 mesh 已经形成。停掉之后的消息，10 次都全部送达，跨子网投递率也是 1.00。router 在整个过程中保持运行。全连接时间的 p90 升到约 5.1 s，是因为 10 次里有 2 次直到约 5.1 s 才连上最后一个跨子网节点；这两次最终仍是 4 个对等节点，投递率仍是 1.00。

### 关闭 bootnode 后的新节点

原有 5 个节点先组网，然后停掉 bootnode，再启动两个新节点。一个只拿已停止 bootnode 的地址，一个拿仍在线的 `node-1` 地址。下表是 10 次运行的中位数，以及最小–最大。`peers` 不计 bootstrap 连接。

| 模式 | 新节点 | 非 bootstrap 对等节点 | rendezvous 发现数 | 进入 mesh | 收到消息 |
|---|---|---|---|---|---|
| server | 存活节点引导 | 4 (4–4) | 5 (5–5) | 1 | 165 (165–165) |
| server | 已停止 bootnode 引导 | 0 | 0 | 0 | 0 |
| auto | 存活节点引导 | 0 | 0 | 1 | 165 (165–165) |
| auto | 已停止 bootnode 引导 | 0 | 0 | 0 | 0 |

解读：

- mesh 就绪时间大多落在约 101 ms。这段时间来自 go-libp2p-pubsub 的 `GossipSubHeartbeatInitialDelay`（默认 100 ms）。DHT auto 的首次连接更晚，所以“首次连接后到 mesh”的中位数只有约 19 ms。
- 同一 bridge 上，mDNS 首次发现中位数约 8 ms，首次连接约 19 ms。10 次里有 9 次达到全连接。第 5 次里，`node-4` 和 `node-5` 都通过 mDNS 发现了对方，但两边同时向对方拨号。日志里的失败原因是 TLS 握手冲突：等待 ServerHello 时收到了对方的 ClientHello。这两个节点因此都只连上另外 3 个节点。GossipSub 仍通过已连接的节点把消息转到了全部节点，投递率仍是 1.00。少数入站连接在发现记录写上之前就建立了，因此被标成 `dht-routing`，该场景并没有启动 DHT。
- DHT server 的首次连接中位数约 22 ms，早于 rendezvous 首次发现（约 74 ms）。这些连接全部记为 `dht-routing`：kad-dht 在路由表刷新和查询时就会拨号。rendezvous 最终仍找到其余 4 个节点。
- `--dht-mode auto` 在容器网段上保持 client。首次连接中位数约 73 ms，和 rendezvous 首次发现几乎同时。连接大约一半来自 `rendezvous`，一半来自随后的 `dht-routing`。
- 错误 rendezvous 的 rendezvous 发现数是 0，首次 rendezvous 发现为缺失，总对等节点数仍是 4，连接全部来自 `dht-routing`，投递率仍是 1.00。在 DHT server 网络里，共享同一个 bootnode 的 server 节点会在 DHT 路由过程中互相连接，GossipSub 因此仍能连通。
- 没有 bootstrap、同时关闭 mDNS 时，10 次都是 0 个对等节点，投递率 0。
- 两个子网里，mDNS 只找到同子网节点：跨子网对等节点数是 0，跨子网投递率是 0，总投递率 0.40，正好是同子网内部的投递。DHT 经独立 router 转发后，每个节点都连上其余 4 个节点，跨子网投递率 1.00。mesh 形成后再停掉 bootnode，跨子网投递仍然保持 1.00，因为转发由 router 负责。
- 关闭 bootnode 之后，已形成的 mesh 继续以 1.00 投递。只拿着已失效 bootnode 地址的新节点，server 和 auto 都无法加入。
- server 模式下，改用存活节点地址的新节点能通过 rendezvous 找到原有节点，非 bootstrap 对等节点数为 4，并收到 165 条消息。原节点后来又发现了这个新加入者，所以该场景的 rendezvous 发现节点数中位数是 5。
- auto 模式下，用存活节点引导的新节点 rendezvous 发现数是 0，非 bootstrap 对等节点数也是 0。它仍然进入了 mesh，并收到 165 条消息，因为 bootstrap 连接把它直接接到了一个还在 mesh 里的节点。provider 记录原先只放在 bootnode 上；bootnode 停掉之后，存活的 client 不会把这些记录补给新节点。新节点收到消息，靠的是这条引导连接。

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

go run ./cmd/node --discovery mdns --mdns-tag mylab-gossip-discovery --topic gossip-discovery/messages/v1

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
