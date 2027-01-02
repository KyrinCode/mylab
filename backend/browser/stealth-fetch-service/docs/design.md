# 设计

需求见 [requirements.md](requirements.md)。配置、部署和用法见 [README.md](../README.md)。当前代码已接上 `PatchrightDriver`、插件自动加载，以及 CLI 的 `login` / `selftest`。单元测试仍用 FakeDriver。

## 1. 目标与非目标

目标：

1. 主应用只声明要哪一页。服务返回原始 `html`、`final_url`、目标站状态、`login_state`、尝试统计，以及可选截图。
2. 用 Patchright 掌握真实 Chrome 身份：headed、`launch_persistent_context`、`no_viewport=True`、不改 UA。
3. 每个站点账号独占一份 profile。浏览器在服务进程存活期间常驻。
4. 站点差异放进插件。路由键是 `session_id → site_id`。
5. 人工输入只体现为 Job 的 `needs_input`。服务不做终端 I/O。
6. 以后接爬虫应用时，只加插件和调用方。

非目标：多 worker、代理池、多厂商挑战链、Camoufox / 云浏览器、Cookie 回传、服务内 VNC 管理、插件沙箱。TOTP / IMAP、Telegram / Webhook 若需要，以后做成插件工具或独立客户端。

## 2. 术语

| 术语 | 含义 |
|---|---|
| session | 一个站点账号。对应一份 profile、一份 SQLite 记录。 |
| profile | Chrome persistent user data 目录，保存 Cookie、localStorage 和 clearance。 |
| Job | 一次 fetch。只存在内存里。 |
| `needs_input` | Job 在等人工输入。此时 worker 仍被占用。 |
| `LoginState` | 被动登录检查的三态：`logged_in` / `logged_out` / `unknown`。 |
| clearance | Cloudflare 通过后留在 profile 里的状态。出现 `cf_clearance` 不等于挑战已通过。 |
| interstitial | 整页挑战，必须先过关才能看到正文。 |
| widget | 嵌在表单或正文里的 Turnstile，页面主体已经出来。 |
| 服务层错误 | 用 HTTP 状态表达，例如 400 / 401 / 409 / 503 / 500。 |
| 目标层错误 | HTTP 200 且 `ok:false`，例如挑战失败、要登录、浏览器崩溃。 |

## 3. 架构与核心原则

```mermaid
flowchart LR
  App[爬虫应用] -->|POST /v1/fetch| API[FastAPI]
  CLI[stealth-fetch-cli] -->|poll + input| API
  API --> Q[有界作业队列]
  Q --> Worker[单 worker]
  Worker --> Sess[SessionManager]
  Worker --> Plug[PluginRegistry]
  Worker --> CF[Cloudflare]
  Sess --> Drv[BrowserDriver]
  Plug --> Cred[CredentialStore]
  Drv --> Chrome[Google Chrome + profile]
```

原则：

- 主应用与 fetch service 分开。服务不解析业务。
- FastAPI 处理器、有界队列和单 worker 跑在同一个 asyncio 事件循环里。lifespan 启动 worker。
- API 只入队和等待。同步等待是 `await` Job 的完成或 `needs_input` 事件，超时为 `sync_wait_s`。
- 队列满返回 503，不创建失败 Job。`needs_input` 期间 worker 继续占用，因为只有一个浏览器。
- 每个站点记录 `next_allowed_at`。worker 挑选最早且站点已就绪的 Job，不在锁里 sleep。
- 登录检查失败闭合。`UNKNOWN` 视为未登录，除非 URL 落在插件的 `public_paths`。
- Cloudflare 必须 detect → click → wait → re-detect。不把 `cf_clearance` 当成功。
- 只 launch persistent context。profile 必须在 `profile_root` 下，并拒绝系统默认 Chrome 目录。
- API 绑 `127.0.0.1`，bearer token 来自 `STEALTH_FETCH_TOKEN`。

## 4. 代码组织

```
backend/browser/stealth-fetch-service/
  README.md                 # 问题、结论、配置、部署、用法
  docs/requirements.md      # 核心需求与待验证能力
  docs/design.md            # 本设计
  config.example.yaml       # 配置样例
  pyproject.toml
  Dockerfile
  deploy/entrypoint.sh      # Xvfb；VNC 按需
  src/stealth_fetch/
    models.py               # 请求、结果、会话、作业、登录态、挑战结果
    errors.py               # 两层错误码
    config.py               # YAML 配置
    driver.py               # BrowserDriver、FakeDriver、PatchrightDriver
    cloudflare.py           # 结构信号检测与复检
    session.py              # SQLite 会话、profile 锁、常驻浏览器
    plugins.py              # 插件协议、ask_human、站点绑定
    credentials.py          # 本地凭据；文件必须 0600
    orchestrator.py         # 队列、单 worker、异常映射
    api.py                  # FastAPI 应用与 lifespan
    client.py               # 爬虫应用用的薄客户端
    cli.py                  # login / input / selftest
  sites/
    _template.py            # 新插件模板
    sample_site.py          # 测试用示例插件
  tests/test_skeleton.py    # FastAPI TestClient + FakeDriver
  tests/test_real_selftest.py  # 需 STEALTH_FETCH_REAL=1
```

`create_app()` 默认装配 `PatchrightDriver`，并从 `sites_dir`、`sites_dir/private` 以及 `extra_sites_dirs` 加载插件。测试注入 FakeDriver 和手工注册的插件。`PatchrightDriver.launch` 只调用 `launch_persistent_context`，参数限于 `channel`、`executable_path`、`headless=False`、`no_viewport=True`、`chromium_sandbox`，以及可选 `proxy`。不设 viewport、UA 或额外 stealth 参数。崩溃靠 context `close` / browser `disconnected` 与 `is_alive` 判断。

## 5. 关键数据模型

**FetchRequest**：`url`、`session_id`、`want_screenshot`、`timeout_s`、可选 `wait_for` / `wait_timeout_s`。不含密码、Cookie、UA、proxy。

**FetchResult**：`ok`、`html`、`final_url`、`target_status`、`login_state`、`stats{attempts, challenge_seen, challenge_outcome, relogged}`，失败时的 `error_code` / `retryable`。非 HTML 为 `UNSUPPORTED_CONTENT`。正文超过 `max_body_bytes` 也报错。`target_status` 可空。挑战通过后，它取最终主文档响应的状态；拿不到这次响应时记为 null，不沿用挑战页的 403。

**Session**：SQLite 保存 `session_id`、`site_id`、`created_at`、`cooldown_until`、`consecutive_failures`、`last_success_at`、`state`。profile 路径由 `profile_root / session_id` 生成。

**Job**：内存对象。`needs_input` 时带 `HumanInputRequest`：`input_request_id`、`kind`（`text`|`confirm`）、`prompt`、可选截图。已结束 Job 按 `job_ttl_s` 清理。进程重启丢失 Job；调用方拿旧 `job_id` 会 400。

**SitePlugin**：`site_id`、`allowed_domains`、`min_interval_s`、`public_paths`、`passive_logged_in`、`login`。模板的 `passive_logged_in` 抛 `NotImplementedError`。

## 6. 状态机

### Job

```mermaid
stateDiagram-v2
  [*] --> queued
  queued --> running
  queued --> failed
  running --> needs_input
  needs_input --> running
  running --> succeeded
  running --> failed
  needs_input --> failed
```

转换只走 `transition_job`。`POST /v1/fetch` 在进入 `needs_input` 时立刻 202，并带上输入提示。`POST /v1/jobs/{id}/input` 必须带匹配的 `input_request_id`；过期、重复或不匹配返回 409。

### Session

```mermaid
stateDiagram-v2
  [*] --> ready
  ready --> needs_login: 被动检查未登录或未知
  needs_login --> ready: 登录成功
  needs_login --> needs_login: 登录失败
  ready --> cooldown: 硬拦截
  needs_login --> cooldown: 硬拦截
  cooldown --> ready: cooldown_until 已过
```

冷却和会话状态写入 SQLite，可跨重启。冷却中的会话在入队前直接 409，不创建 Job。

### 挑战结果

`ChallengeResult`：`none` / `passed` / `failed` / `blocked`。

- 未检测到挑战：`none`，继续取正文。
- 点击并复检后挑战消失：`passed`。
- 软失败：reload 后再走一轮。仍失败则为 `failed`，对外 `CHALLENGE_FAILED`。
- 硬拦截：`blocked`，写入冷却，对外 `BLOCKED`。managed challenge 常见 `403` + `cf-mitigated: challenge`，这是可点击挑战，不是硬拦截。只有 `cf-mitigated: block`，或 403/503 且出现 1020、又没有挑战标记时，才判硬拦截。

检测用结构信号：`cf-mitigated` 响应头、`_cf_chl_opt` / `challenge-platform` 脚本、`challenges.cloudflare.com` iframe、带挑战标记的 403/503、URL 中的 `__cf_chl_rt_tk`。widget 与 interstitial 分开标记。找到框后默认等约 5s 再点；iframe 最多等约 12s；点击后最多约 25s 内复检。点击点为框左边 +30px、垂直居中，鼠标沿二次 Bézier 走 18–28 步。

## 7. API 与错误模型

```
POST /v1/fetch
GET  /v1/jobs/{id}
GET  /v1/jobs
POST /v1/jobs/{id}/input
POST /v1/sessions
GET  /v1/sessions
GET  /v1/sessions/{id}
GET  /healthz
```

服务层：400 坏请求或 URL 不属于该站点，401 未授权，409 冷却或 input 冲突，503 队列满，500 内部错误。

目标层：HTTP 200 + `ok:false`。

| 情况 | 代码 |
|---|---|
| 挑战未过 | `CHALLENGE_FAILED` |
| 硬拦截 | `BLOCKED` |
| 登录失败 / 缺凭据 | `LOGIN_REQUIRED` |
| 超时 | `TIMEOUT` |
| 导航失败 | `NAVIGATION_ERROR` |
| 人工输入超时 | `HUMAN_INPUT_TIMEOUT` |
| 插件抛错 | `PLUGIN_ERROR` |
| 浏览器崩溃且重试仍失败 | `BROWSER_CRASHED` |
| 非 HTML 或正文过大 | `UNSUPPORTED_CONTENT` |
| 其他 | `INTERNAL` |

异常到错误码的映射只放在编排器的 `map_exception`。202 之后以 `GET /v1/jobs/{id}` 的最终状态为准。

主路径：校验 token、会话和 URL 域，入队；worker 开新 tab，导航，可选 `wait_for`，处理 Cloudflare，做被动登录检查，必要时登录和 `ask_human`，关闭 tab，返回结果。每次 fetch 新开 tab。单次 fetch 有 `fetch_timeout_s` 看门狗。崩溃后确认旧进程退出，relaunch，并自动重试一次。

## 8. 经验约束

2027-01-01，机房 IP，无代理，每项 2 次：

- Cloudflare Kitesurf 过不了 Turnstile：挑战域 403，请求带 `CF-Worker` 与 Web Bot Auth 头。
- Managed challenge 只有 Patchright headed + 真实 Chrome + 拟人点击 2/2。Headless、Camoufox、CloakBrowser、SeleniumBase UC/CDP 均为 0/2。这 2/2 是 Linux headed + Xvfb。
- 点击：等约 5s；找 `challenges.cloudflare.com` frame；跳过边长小于 20px；点左边 +30px、垂直居中；二次 Bézier 18–28 步。
- Scrapling 0.5.4 在同一台机器上，所有配置都没过上述两个 managed challenge。对照重跑时，Patchright 基线仍是 2/2。
- CLI 带调试端口启动 Chrome，再经 CDP attach，即使驱动层换成 Patchright 也会失败。
- 出现 `cf_clearance` 不等于挑战通过。Scrapling issue #661 显示 CF 会签发并拒绝 clearance；`cf_chl_rc_ni` 会递增。
- Patchright 在未传 `chromium_sandbox=True` 时会加上 `--no-sandbox`。macOS 上的 Chrome 会显示 unsupported command-line flag 横幅。默认传入 `chromium_sandbox=True`；部分 Linux / Docker 环境可能需要关掉。

## 9. 已知限制与开放问题

仍开放：

1. 用已验证配置复测 Cloudflare 通过率，包括 local 真 Chrome、Linux Xvfb，以及 Docker 镜像。
2. 服务重启后 session / clearance 是否仍可用。
3. 人工输入端到端，以及崩溃恢复，要在真浏览器上验证。
4. Apple Silicon 上 Docker + amd64 Chrome 的可运行性和挑战通过率。
5. 家宽 IP 变更后如何发现并处理。
6. 具体站点是否允许自动化，由使用方判断。

本轮接受、暂不实现：

- 请求没有幂等键。
- 失败截图只留在内存，不落盘。
- 常驻 Chrome 跨自动升级后的协议不匹配，尚未做版本检测和 recycle。
- fetch 合同只覆盖打开一页。页内点击、翻页以后再加。
- 真浏览器通过率、重启后 clearance、人工输入端到端和崩溃恢复，仍待所有者 Mac 实测。
