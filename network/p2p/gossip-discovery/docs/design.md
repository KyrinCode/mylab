# 设计

需求见 [requirements.md](requirements.md)。配置、部署和用法见 [README](../README.md)。

## 目标与非目标

目标：

- 在同一套节点程序上比较 mDNS 和 Kademlia DHT 如何把 GossipSub 节点连起来。
- 把发现、连接、首次 GRAFT、mesh 大小和投递分开测量。
- 覆盖同一 bridge、两个隔离子网，以及组网后关闭 bootnode。

非目标：

- 网络损伤、超过 GossipSub 度数 D 的规模扫描、NAT 穿透、中继和 QUIC。
- 公网 Amino DHT。本实验使用协议前缀 `/mylab`。
- 把 bootnode 同时当作跨子网路由器。跨子网转发由独立的 router 容器负责。

## 概念和术语

| 术语 | 含义 |
|---|---|
| mDNS | 局域网组播发现。本实验的 service tag 是 `mylab-gossip-discovery`。组播停在各自的 bridge 里。 |
| Kademlia DHT | 分布式哈希表。节点用它查找某个 rendezvous 下的提供者。 |
| rendezvous | DHT 上的会合名字。默认 `mylab/gossip-discovery/v1`。节点 Advertise 自己，再用 FindPeers 查找别人。 |
| bootnode | 只做 DHT 引导的节点。它不订阅实验 topic。 |
| GossipSub mesh | 某个 topic 上由 GRAFT 建立、由 PRUNE 拆除的转发邻居集合。 |
| GRAFT / PRUNE | GossipSub 把一个 peer 加入或移出 mesh 的控制消息。 |
| DHT server 模式 | `--dht-mode server`。节点接受 DHT 查询，并可能在路由过程中直接连上其他节点。 |
| DHT auto 模式 | `--dht-mode auto`。在本实验的容器网段上，节点保持 client，主要靠 rendezvous 查找结果去连接。 |
| 连接来源 | `mdns`、`rendezvous`、`dht-routing`、`bootstrap` 或 `unknown`。 |
| router | 双子集场景里同时接入两个 bridge 并打开 IPv4 转发的容器。它不是 bootnode。 |

## 架构与核心原则

节点进程只做四件事：启动 TCP host、按配置发现 peer、加入一个 GossipSub topic、把事件写成 JSONL。发现模块找到 peer 后交给 host 连接。GossipSub 不区分 peer 是怎么来的。

分析不在节点里做。`analyze` 读取各节点的 JSONL，按集群时间计算指标。跨节点时间比较依赖所有容器共用宿主机时钟。

双子集场景里，subnet A 和 subnet B 是两个 bridge。节点把另一侧网段的路由指向 router。bootnode 也接入两个 bridge，但只提供引导地址。关掉 bootnode 不会拆掉跨子网路由。

## 代码组织

```
cmd/node          节点入口
cmd/bootnode      引导节点入口
cmd/analyze       分析入口
internal/runtime  host、mDNS、DHT、GossipSub、事件写入、连接来源
internal/analysis 读取 JSONL、计算单次和多次运行指标
deploy/           镜像、entrypoint、Compose
scripts/          本机冒烟测试和 Docker 场景
docs/             需求和设计
```

## 关键数据

每条 JSONL 事件包含 `ts_unix_nano`、`node`、`peer_id`、`type` 和 `fields`。

| type | 主要字段 |
|---|---|
| `start` | `discovery`、`dht_mode`、`listen` |
| `peer_discovered` | `remote_peer`、`source` |
| `peer_connected` | `remote_peer`、`source`、`direction`、`bootstrap`、`addr` |
| `first_graft` | `remote_peer` |
| `message_published` | `sender_id`、`seq`、`sent_unix_nano` |
| `message_received` | `sender_id`、`seq`、`from`、`latency_ms` |
| `stop` | `mesh_size` |

消息正文是 JSON：`sender_id`、`seq`、`sent_unix_nano`、`body`。

指标定义与 README 一致。集群时间从本次运行第一个节点的 `start` 起算。`mesh_size` 是 topic 上的 mesh 成员数：GRAFT 时加入，PRUNE 时移除。它取运行结束前最后一次采样，再对节点求平均。它不是 `Topic.ListPeers()` 返回的已连接订阅者数量。

入站连接若本地来源是 `unknown`，分析器在对端 2 秒内最近的一次出站连接上取来源。对等节点数大于 0 且发布数为 0 时，分析失败。

## 生命周期

节点启动：

1. 校验 `--discovery` 和 `--dht-mode`。
2. 创建只监听 TCP 的 host，写出 `start`，并登记连接通知。
3. 加入 topic 并开始订阅。
4. 按配置启动 mDNS、DHT，或两者。
5. 发现服务启动成功后，开始每 200 ms 采样一次 mesh 大小。
6. 等待 `publish-delay`，再按间隔发布。`--count 0` 表示一直发布到退出。
7. 到达 `--duration` 或收到信号后，写入 `stop` 和最后一次 mesh 大小。

DHT 就绪：

1. 创建带 `/mylab` 前缀的 DHT，并调用 Bootstrap。
2. 并行连接 bootstrap 地址。
3. 若没有 bootstrap，DHT 发现保持空闲。
4. 否则等待路由表非空，再等待一次 refresh。超时只记日志。
5. 就绪后 Advertise 当前 rendezvous，然后循环 FindPeers。FindPeers 间隔从 300 ms 起，按 1.6 倍退避，上限 4 s。同一 peer 只把第一次查找结果交给连接逻辑。

mesh 跟踪：

1. 收到本 topic 的 GRAFT 时，把该 peer 加入本地 mesh 集合。第一次 GRAFT 额外写 `first_graft`。
2. 收到本 topic 的 PRUNE 时，把该 peer 移出集合。
3. 采样协程只在发现服务启动成功后运行，并在节点上下文结束时退出。

连接来源：

1. 发现回调先记下该 peer 的第一种 mDNS 或 rendezvous 来源。
2. 连接建立时，bootstrap peer 记为 `bootstrap`。
3. 已有发现记录时，使用该记录。
4. 没有发现记录的出站连接，在启用 DHT 时记为 `dht-routing`，否则记为 `unknown`。
5. 没有发现记录的入站连接记为 `unknown`，留给分析器回填。
