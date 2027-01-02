# mylab

个人技术实验室：收集区块链、零知识证明、密码学、网络和后端方向的技术验证与学习 PoC。每个实验独立成目录，围绕一个具体的技术问题，同时记录代码和结论。

> ⚠️ 本仓库所有内容均为实验性质，未经审计，请勿用于生产环境，尤其是密码学相关代码。

## 目录结构

| 目录 | 范围 | 子目录 |
|---|---|---|
| `blockchain/` | 区块链底层技术 | `op-stack/` `consensus/` `interop/` `wallet/` |
| `zkp/` | 零知识证明 | `protocols/` `pcs/` `zkvm/` `privacy/` `apps/` |
| `crypto/` | 密码学 | `dsa/` `pqc/` |
| `network/` | 网络协议 | `quic/` `p2p/` |
| `backend/` | 通用后端技术 | `kafka/` `redis/` `grpc/` `browser/` |
| `tools/` | 工具 | `agents/` `bots/` |

目录在第一个实验放进来时再创建，子目录会随需求增减。

## 实验索引

| 实验 | 路径 | 要验证的问题 | 状态 |
|---|---|---|---|
| stealth-fetch-service | `backend/browser/stealth-fetch-service/` | 如何把「用可信浏览器身份拿到页面」做成可自托管、可插拔的独立服务 | `wip` |
| gossip-discovery | [network/p2p/gossip-discovery/](network/p2p/gossip-discovery/) | mDNS 与 DHT 发现 GossipSub 节点的耗时、依赖条件、跨子网差异，以及组网后关闭 bootnode 的影响 | done |

状态取值：`wip`（进行中）、`done`（已有结论）、`dropped`（已放弃）。

## 约定

新增实验的目录规则、README 模板和提交规范见 [AGENTS.md](AGENTS.md)，人和 AI 代理遵循同一套约定。
