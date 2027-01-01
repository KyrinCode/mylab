# 需求

本实验要验证：单用户、家宽出口下，能否用常驻的真实 Chrome 稳定拿到受 Cloudflare 保护的页面，并把这件事做成可给爬虫应用调用的独立服务。

详细设计见 [design.md](design.md)。配置、部署和用法见 [README.md](../README.md)。

## 核心功能

1. 用 Patchright 启动常驻、headed 的真实 Google Chrome。只接受 `launch_persistent_context`，不接受 CLI 调试端口后再 CDP attach。
2. 从家宽住宅 IP 直连，处理 Cloudflare managed challenge 和 Turnstile。
3. 单用户、串行。同一时刻只有一个浏览器作业。
4. 每个站点账号一份 persistent session / profile。Cookie 和 clearance 留在 profile 里，不回传给调用方。
5. 站点差异放进插件：被动登录检查、登录流程、必要时的人工输入。
6. 给爬虫应用提供 HTTP API：提交 fetch、查询作业、提交人工输入、注册和查询会话。
7. 默认在 macOS 本机跑。可选 Docker + Xvfb，需要看屏幕时再开 VNC。

## 要验证的能力

1. 已验证配置下的 Cloudflare 通过率：headed、`channel=chrome`、persistent context、`no_viewport=True`、不改 UA、拟人点击。
2. 服务重启后，session 和 clearance 是否仍留在 profile 里。
3. 人工输入从 `needs_input` 到 CLI 提交、再到作业结束的端到端流程。
4. 浏览器崩溃后的检测、重启和一次自动重试。
5. Apple Silicon 上 Docker + amd64 Chrome 的可运行性和挑战通过率。

## 约束与非需求

- 不做并发抓取，不做多 worker。
- 不做代理池或出口轮换。默认家宽直连，最多留一个可选 `proxy` 字段。
- 不把 Cookie 交给普通 HTTP 客户端。
- 不做多厂商挑战链，不引入 Camoufox 或云浏览器。
- 服务内不管理 VNC；VNC 只属于 Docker 部署。
- 不做插件沙箱。插件是所有者自己的代码。
- 真浏览器驱动、插件自动加载和 CLI `login` / `selftest` 已实现。家宽实测、真实站点插件和 Docker 复测仍待完成。
