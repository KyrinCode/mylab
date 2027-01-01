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

每个节点把带时间戳的事件写成 JSONL：`start`、`peer_discovered`、`peer_connected`、`first_graft`、`message_published`、`message_received`、`stop`。每条连接都记录方向 `inbound` 或 `outbound`。本地还没有发现记录时，入站连接记为 `unknown`。分析器在对端 2 秒内最近的一次出站连接上取来源，用来回填这条入站连接。出站连接如果既不是 bootstrap，也没有本地发现记录，并且节点启用了 DHT，则记为 `dht-routing`。`stop` 只记录结束前最后一次采样的 mesh 大小。

### 时间基准

- **节点时间**：从该节点自己的 `start` 事件起算。
- **集群时间**：从本次运行里第一个节点的 `start` 起算。表中的发现、连接、全连接和首次 GRAFT 都用集群时间。
- **启动错开** `launch_stagger_ms`：最后一个节点的 `start` 减去第一个节点的 `start`。`compare.sh` 用 `docker compose up -d` 同时拉起容器，这个值是容器实际启动完成的时间差，不是脚本里的顺序等待。
- 跨节点时间比较依赖所有容器共用宿主机时钟。`bootnode-killed-at` 也用宿主机的 `date +%s%N` 写入。

### 指标

| 名称 | 定义 |
|---|---|
| `time_to_first_mdns_discovery_ms` | 任一节点第一次记录到 `source=mdns` 的 `peer_discovered` |
| `time_to_first_rendezvous_discovery_ms` | 任一节点第一次记录到 `source=rendezvous` 的 `peer_discovered` |
| `time_to_first_connection_ms` | 任一节点第一次连上另一个实验节点。bootstrap 连接不计入 |
| `time_to_full_connectivity_ms` | 每个节点都连上其余全部实验节点的时刻。有节点未连全时记为缺失 |
| `time_to_first_graft_ms` | 每个节点都出现第一次 GRAFT 的时刻。这只说明 mesh 开始形成，不代表 mesh 已经覆盖全部节点 |
| `mesh_size` | 各节点在 topic `gossip-discovery/messages/v1` 上的 mesh 成员数，取运行结束前最后一次采样，再对节点求平均。成员集合在 GRAFT 时加入该 peer，在 PRUNE 时移除。这不是 `Topic.ListPeers()` 返回的已连接订阅者数量 |
| `time_from_first_connection_to_first_graft_ms` | 各节点从自己的首次连接到自己的首次 GRAFT，再取中位数 |

发现按 peer 去重。`both` 场景另外记录每个 peer 第一次被哪种发现源看到。某个指标的中位数如果不是来自全部 10 次运行，表中写明 `n/N`。

每个场景 5 个 gossip 节点，重复 10 次。表中给出中位数，以及 p90 和最小–最大。

`compare.sh` 用一份 `deploy/compose.yml` 跑全部场景，靠 Compose profile 选择同一 bridge 或双子集。多子网里 `node-a-*` 在 subnet A，`node-b-*` 在 subnet B。单独的 `router` 容器同时接入两个网络，只做 IP 转发。各子网节点把另一侧网段的路由指向这个 router。bootnode 也同时接入两个网络，但只作为 DHT 引导节点。关掉 bootnode 不会拆掉跨子网路由。mDNS 组播仍停在各自的 bridge 里。

## 结论

Docker bridge 上实测。除特别说明外，每个场景 10 次；括号内依次为 p90、最小–最大。时间单位是毫秒。

### 同一 bridge

| 场景 | 启动错开 | 首次 mDNS 发现 | 首次 rendezvous 发现 | 首次连接 | 全连接 | 首次 GRAFT | 首次连接后到首次 GRAFT | 投递率 | 对等节点数 | mesh 大小 |
|---|---|---|---|---|---|---|---|---|---|---|
| mDNS | 37.18 (45.29; 29.59–50.97) | 7.47 (13.67; 2.35–14.72) | 缺失 | 17.03 (21.22; 14.32–27.49) | 60.28 (64.59; 45.95–65.42) | 101.85 (102.72; 101.13–103.18) | 74.61 (82.62; 64.22–83.01) | 1.00 | 4 | 4 |
| DHT server | 35.41 (87.62; 32.21–89.63) | 缺失 | 69.64 (88.07; 65.45–92.20) | 24.04 (35.78; 16.06–44.94) | 63.64 (116.55; 55.21–117.05) | 102.29 (181.08; 100.96–187.34) | 57.08 (73.42; 50.72–83.18) | 1.00 | 4 | 4 |
| DHT auto | 56.43 (94.51; 27.89–98.74) | 缺失 | 67.93 (78.73; 60.47–130.80) | 69.93 (80.60; 62.26–133.15) | 119.09 (158.66; 90.74–161.37) | 134.88 (180.81; 101.12–199.19) | 27.28 (34.54; 15.15–37.59) | 1.00 | 4 | 4 |
| both | 46.02 (90.53; 34.13–117.55) | 12.46 (22.90; 4.66–82.00) | 84.08 (124.22; 64.48–154.14) | 21.45 (32.84; 14.63–92.74) | 86.27 (122.69; 66.49–147.61) | 102.59 (136.43; 100.99–181.66) | 62.04 (76.26; 43.97–78.63) | 1.00 | 4 | 4 |
| 错误 rendezvous，server | 57.34 (95.27; 27.65–103.83) | 缺失 | 缺失 | 40.13 (65.28; 17.66–100.29) | 89.48 (126.15; 71.55–127.82) | 104.75 (175.09; 100.89–196.67) | 50.15 (67.95; 40.48–76.14) | 1.00 (1.00; 0.00–1.00) | 4 | 4 |
| 错误 rendezvous，auto | 57.97 (83.20; 37.00–91.50) | 缺失 | 缺失 | 缺失 | 缺失 | 缺失 | 缺失 | 0.00 | 0 | 0 |
| 无 bootstrap | 30.42 (42.12; 25.51–50.29) | 缺失 | 缺失 | 缺失 | 缺失 | 缺失 | 缺失 | 0.00 | 0 | 0 |
| 关闭 bootnode，server | 69.83 (96.22; 23.24–99.23) | 缺失 | 71.55 (128.03; 64.04–129.05) | 21.96 (73.23; 12.36–75.97) | 82.74 (119.84; 48.80–5120.65) | 102.01 (165.45; 101.14–182.47) | 64.17 (75.97; 25.30–83.03) | 1.00 | 4 | 5 |
| 关闭 bootnode，auto | 75.98 (87.93; 29.86–95.29) | 缺失 | 69.79 (105.85; 64.10–122.90) | 72.95 (107.90; 65.83–125.43) | 139.59 (153.94; 91.21–159.65) | 155.61 (183.98; 101.36–188.59) | 20.58 (31.48; 13.79–32.55) | 1.00 | 4 | 4.20 |

关闭 bootnode 的两个场景里，原节点的 mesh 大小包含后来加入的新节点，所以 server 模式是 5，auto 模式是 4.20。对等节点数仍只统计原有 5 个节点之间的连接。

延迟（各次运行的分位数，再对 10 次取中位数）：

| 场景 | p50 | p95 | p99 |
|---|---|---|---|
| mDNS | 0.65 (0.73; 0.54–0.77) | 1.18 (1.39; 0.97–1.42) | 1.53 (1.78; 1.19–2.10) |
| DHT server | 0.82 (0.87; 0.64–0.88) | 1.38 (1.74; 1.10–1.86) | 1.92 (2.25; 1.50–3.42) |
| DHT auto | 0.74 (0.80; 0.67–0.88) | 1.28 (1.41; 1.15–1.79) | 1.64 (2.10; 1.38–3.91) |
| both | 0.73 (0.90; 0.67–0.94) | 1.46 (1.64; 1.17–1.82) | 1.86 (2.90; 1.46–3.04) |
| 错误 rendezvous，server | 0.81 (1.19; 0.72–1.19)，9/10 | 1.30 (1.96; 1.14–1.96)，9/10 | 2.10 (2.75; 1.27–2.75)，9/10 |
| 错误 rendezvous，auto | 缺失 | 缺失 | 缺失 |
| 无 bootstrap | 缺失 | 缺失 | 缺失 |

连接来源（10 次合计，不含 bootstrap）。入站连接已经按对端的出站记录回填：

| 场景 | 方向 | mdns | rendezvous | dht-routing | unknown |
|---|---|---:|---:|---:|---:|
| mDNS | outbound | 119 | 0 | 0 | 0 |
| mDNS | inbound | 81 | 0 | 0 | 0 |
| DHT server | outbound | 0 | 0 | 106 | 0 |
| DHT server | inbound | 0 | 0 | 94 | 0 |
| DHT auto | outbound | 0 | 100 | 0 | 0 |
| DHT auto | inbound | 0 | 100 | 0 | 0 |
| both | outbound | 117 | 0 | 0 | 0 |
| both | inbound | 83 | 0 | 0 | 0 |
| 错误 rendezvous，server | outbound | 0 | 0 | 107 | 0 |
| 错误 rendezvous，server | inbound | 0 | 0 | 93 | 0 |
| 错误 rendezvous，auto | outbound | 0 | 0 | 0 | 0 |
| 错误 rendezvous，auto | inbound | 0 | 0 | 0 | 0 |
| 无 bootstrap | outbound | 0 | 0 | 0 | 0 |
| 无 bootstrap | inbound | 0 | 0 | 0 | 0 |
| 关闭 bootnode，server | outbound | 0 | 1 | 101 | 0 |
| 关闭 bootnode，server | inbound | 0 | 1 | 97 | 0 |
| 关闭 bootnode，auto | outbound | 0 | 100 | 0 | 0 |
| 关闭 bootnode，auto | inbound | 0 | 100 | 0 | 0 |

`both` 场景里，每个 peer 的第一次发现全部来自 mDNS：10 次合计 200 次，rendezvous 作为首次发现源的次数是 0。rendezvous 随后仍找到了其余 4 个节点。

### 两个子网

subnet A 放 3 个节点，subnet B 放 2 个节点。A 侧同子网对等节点数应为 2，B 侧应为 1。全连通时，A 侧跨子网对等节点数应为 2，B 侧应为 3。

| 场景 | 首次 mDNS 发现 | 首次 rendezvous 发现 | 首次连接 | 全连接 | 首次 GRAFT | A 同子网 | A 跨子网 | B 同子网 | B 跨子网 | 投递率 | 跨子网投递率 | mesh 大小 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| mDNS 双子集 | 23.78 (39.60; 5.02–40.50) | 缺失 | 33.20 (47.52; 16.69–49.33) | 缺失 | 111.95 (155.86; 102.26–155.86)，9/10 | 2.00 (2.00; 1.00–2.00) | 0 | 1.00 (1.00; 0.00–1.00) | 0 | 0.40 (0.40; 0.30–0.40) | 0.00 | 1.60 (1.60; 1.20–1.60) |
| DHT 双子集 | 缺失 | 109.37 (143.15; 85.87–154.43) | 43.60 (73.13; 19.09–78.55) | 114.31 (186.77; 76.51–5177.39) | 136.11 (147.80; 101.12–213.35) | 2 | 2 | 1 | 3 | 1.00 | 1.00 | 4 |
| DHT 双子集，关闭 bootnode | 缺失 | 81.68 (108.83; 64.05–111.26) | 39.51 (60.94; 21.13–64.70) | 87.54 (116.73; 63.84–5143.85) | 101.49 (131.37; 101.20–152.31) | 2 | 2 | 1 | 3 | 1.00 | 1.00 | 4 |

mDNS 双子集的 mesh 大小中位数只有 1.60。第 6 次里 B 侧两个节点互相发现后同时拨号，TLS 握手冲突，两边对等节点数和 mesh 大小都是 0，首次 GRAFT 因此只有 9/10 次有值，投递率降到 0.30。这不是全网 mesh。

关闭 bootnode 的双子集场景里，节点持续发布消息。bootnode 在启动后约 14 s 被停掉。停掉之后的消息，10 次都全部送达，跨子网投递率也是 1.00。router 在整个过程中保持运行。

### 关闭 bootnode 后的新节点

原有 5 个节点先组网，然后停掉 bootnode，再启动两个新节点。一个只拿已停止 bootnode 的地址，一个拿仍在线的 `node-1` 地址。`rendezvous 发现数` 来自新节点自己的事件文件，统计它找到了多少个原节点。`原节点连上新节点` 统计有多少个原节点连上了这个新节点。下表是 10 次运行的中位数，以及最小–最大。

| 模式 | 新节点 | 非 bootstrap 对等节点 | rendezvous 发现数 | 原节点连上新节点 | mesh 大小 | 收到消息 |
|---|---|---|---|---|---|---|
| server | 存活节点引导 | 4 | 5 | 5 | 5 | 165 |
| server | 已停止 bootnode 引导 | 0 | 0 | 0 | 0 | 0 |
| auto | 存活节点引导 | 0 | 0 | 1 | 1 | 165 |
| auto | 已停止 bootnode 引导 | 0 | 0 | 0 | 0 | 0 |

解读：

- 首次 GRAFT 大多落在约 101 ms。这段时间来自 go-libp2p-pubsub 的 `GossipSubHeartbeatInitialDelay`（默认 100 ms）。DHT auto 的首次连接更晚，所以“首次连接后到首次 GRAFT”的中位数约 27 ms。
- 同一 bridge 上，mDNS 首次发现中位数约 7 ms，首次连接约 17 ms。10 次都达到全连接，mesh 大小都是 4。连接来源全部是 `mdns`，没有 `dht-routing`。
- DHT server 的首次连接中位数约 24 ms，早于 rendezvous 首次发现（约 70 ms）。这些连接全部记为 `dht-routing`：kad-dht 在路由表刷新和查询时就会拨号。rendezvous 最终仍找到其余 4 个节点。
- `--dht-mode auto` 在容器网段上保持 client。首次连接中位数约 70 ms，和 rendezvous 首次发现几乎同时。回填之后，10 次运行的连接全部来自 `rendezvous`，入站和出站都是 100 条。
- 错误 rendezvous 在 server 模式下，rendezvous 发现数是 0，首次 rendezvous 发现为缺失，总对等节点数仍是 4，连接全部来自 `dht-routing`。投递率中位数是 1.00，但第 7 次节点已经连全、mesh 大小为 4，却没有任何 `message_published` 事件，投递率是 0。日志里没有 publish 失败记录。
- 错误 rendezvous 在 auto 模式下，10 次都只有 bootstrap 连接，实验节点之间的对等节点数是 0，投递率 0。auto 节点在这个网段上保持 client，不会像 server 节点那样靠 DHT 路由互相连上。server 模式的错误 rendezvous 结果不能推到 auto 模式。
- 没有 bootstrap、同时关闭 mDNS 时，10 次都是 0 个对等节点，投递率 0。
- 两个子网里，mDNS 只找到同子网节点：A 侧跨子网对等节点数是 0，B 侧也是 0，跨子网投递率是 0，总投递率中位数 0.40。DHT 经独立 router 转发后，A 侧同子网 2、跨子网 2，B 侧同子网 1、跨子网 3，跨子网投递率 1.00。DHT 双子集有 1 次全连接时间约 5.2 s，关闭 bootnode 的双子集也有 1 次约 5.1 s；这两次最终仍是 4 个对等节点。mesh 形成后再停掉 bootnode，跨子网投递仍然保持 1.00。
- 关闭 bootnode 之后，已形成的 mesh 继续以 1.00 投递。只拿着已失效 bootnode 地址的新节点，server 和 auto 都无法加入。
- server 模式下，改用存活节点地址的新节点自己通过 rendezvous 找到了 5 个原节点，非 bootstrap 对等节点数为 4。5 个原节点也都连上了这个新节点。收到消息的中位数是 165。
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

`compare.sh` 需要 Docker。可用环境变量覆盖次数和场景，例如 `RUNS=10 ./scripts/compare.sh`，或 `SCENARIOS="mdns dht-subnets" RUNS=1 ./scripts/compare.sh`。结论只来自 `compare.sh` 的 Docker 运行。`run-mdns.sh` 和 `run-dht.sh` 只是本机冒烟测试，不作为结论来源。

所有 Docker 场景都要求主机允许容器之间转发。需要同时满足：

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

恢复前先记下原来的值。`compare.sh` 在跑任何 Docker 场景前都会检查这两项；不满足就退出并打印原因。只有显式设置 `APPLY_HOST_NET=1` 时，脚本才会自己改这两项。除 `no-bootstrap` 和 `wrong-rendezvous-auto` 外，任一场景的对等节点数为 0 时脚本失败。后两个场景的对照结果本身就是 0 个对等节点。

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
