# Stealth Fetch Service 设计

精简后的自托管抓取框架。单用户、macOS、串行。主应用只声明要哪一页；本服务用可信浏览器身份把原始结果拿回来。配套代码是可导入骨架，不是成品。

---

## 1. 目标与非目标

目标：

1. 主应用与 fetch service 分开。服务返回 `html`、`final_url`、目标站状态、`login_state`、尝试统计，以及可选截图。
2. 默认用 Patchright + 真实 Google Chrome：headed、`launch_persistent_context`、`no_viewport=True`、不改 UA。不支持 CLI 开调试端口后再 CDP attach。
3. 每个站点账号独占一份 profile。浏览器在服务进程存活期间常驻。
4. 站点差异放进插件。路由键是 `session_id → site_id`；`allowed_domains` 只校验 URL 属于该站点。
5. 人工输入只体现为 Job 的 `needs_input`；服务不做终端 I/O。
6. 以后接具体爬虫应用时，只加插件和调用方，不改核心。

非目标：多 worker、代理池、多厂商挑战链、Camoufox / 云浏览器、Cookie 回传、服务内 VNC 管理、插件沙箱。TOTP / IMAP、Telegram / Webhook 若需要，以后做成插件工具或独立客户端，不进核心。

---

## 2. 实测依据

2027-01-01，机房 IP，无代理，每项 2 次：

- Cloudflare Kitesurf 过不了 Turnstile：挑战域 403，请求带 `CF-Worker` 与 Web Bot Auth 头。
- Managed challenge 只有 Patchright headed + 真实 Chrome + 拟人点击 2/2。Headless、Camoufox、CloakBrowser、SeleniumBase UC/CDP 均为 0/2。
- 这 2/2 是 Linux headed + Xvfb，不是物理显示器。Docker 镜像仍需复测。
- 点击：等约 5s；找 `challenges.cloudflare.com` frame；跳过边长 &lt; 20px；点左边 +30px、垂直居中；二次 Bézier 18–28 步。

经验约束：

- Scrapling 0.5.4 PoC 在同一台机器上，所有配置都没过上述两个 managed challenge。对照重跑时，Patchright 基线（headed、`channel=chrome`、`launch_persistent_context`、`no_viewport=True`、Bézier 点击）仍是 2/2。
- 用 CLI 带调试端口启动 Chrome，再经 CDP attach，即使驱动层换成 Patchright 也会失败。因此只支持 Patchright 自己 launch 的 persistent context。
- 出现 `cf_clearance` 不等于挑战通过。Scrapling issue #661 显示 CF 会签发并拒绝 clearance；重试计数 Cookie `cf_chl_rc_ni` 会递增。

结论：抓取身份必须由自托管的真实 Chrome 掌握。过挑战是本服务内部能力。

---

## 3. 架构

```mermaid
flowchart LR
  App[爬虫应用] -->|POST /v1/fetch| API[HTTP API]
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

| 组件 | 负责 |
|---|---|
| HTTP API | FastAPI + uvicorn；fetch / jobs / input / sessions；bearer token |
| Orchestrator | 入队、单 worker、站点就绪时间、作业状态机、异常映射 |
| SessionManager | SQLite 会话、profile 锁、常驻浏览器、冷却 |
| BrowserDriver | 只 launch persistent context；每次 fetch 新开 tab |
| Cloudflare | 结构信号检测；detect → click → wait → re-detect |
| PluginRegistry | 按 `session.site_id` 取插件；校验 URL 域 |
| CredentialStore | 按 `credential_ref` 取值；文件必须 0600 |
| CLI | `login` / `input` / `selftest` |

串行模型：FastAPI 处理器、有界队列和单 worker 跑在同一个 asyncio 事件循环里。应用 lifespan 启动 worker。同步等待就是 `await` Job 的完成或 `needs_input` 事件，带 `sync_wait_s` 超时。API 只入队和等待。队列满返回 HTTP 503，不创建失败 Job。`needs_input` 期间 worker 仍被占用，因为只有一个浏览器。

每个站点记录 `next_allowed_at`。worker 挑选最早且站点已就绪的 Job，不在锁里 sleep。一个站点的间隔不挡住其他站点的排队 Job。

---

## 4. 模块

```
src/stealth_fetch/
  models.py errors.py config.py
  driver.py cloudflare.py session.py plugins.py credentials.py
  orchestrator.py api.py client.py cli.py
sites/
  _template.py sample_site.py
```

核心仍是约 10 个模块。`client` / `cli` 是接入层。

---

## 5. 接口

```python
class BrowserDriver(Protocol):
    async def launch(self, spec: LaunchSpec) -> BrowserHandle: ...  # 仅 persistent context
    async def new_page(self, handle: BrowserHandle) -> PageHandle: ...
    async def close_page(self, page: PageHandle) -> None: ...
    async def goto(...) -> NavigationInfo: ...
    async def wait_for_selector(self, page, selector: str, timeout_s: float) -> None: ...
    # content / screenshot / frames / click_humanized / current_url / is_alive / close

class SitePlugin(Protocol):
    site_id: str
    allowed_domains: tuple[str, ...]
    min_interval_s: float
    public_paths: tuple[str, ...]

    def passive_logged_in(self, *, final_url: str, html: str) -> LoginState: ...
    async def login(self, ctx: PluginContext) -> LoginOutcome: ...

class PluginContext(Protocol):
    async def credentials(self) -> Credentials: ...
    async def ask_human(self, kind, prompt, *, timeout_s=None, screenshot_png=None) -> str: ...
```

`ask_human` 生成 `input_request_id`，把 Job 标成 `needs_input`，等待匹配的 `POST /v1/jobs/{id}/input`。默认超时用服务级 `human_input_timeout_s`。

`LoginState` 为 `LOGGED_IN` / `LOGGED_OUT` / `UNKNOWN`。模板的 `passive_logged_in` 抛 `NotImplementedError`。`UNKNOWN` 视为未登录，除非 URL 落在插件声明的 `public_paths`。

---

## 6. 数据模型

**FetchRequest**：`url`、`session_id`、`want_screenshot`、`timeout_s`、可选 `wait_for` / `wait_timeout_s`。不含密码、Cookie、UA、proxy。

**FetchResult**：`ok`、`html`、`final_url`、`target_status`、`login_state`、`stats{attempts, challenge_seen, challenge_outcome, relogged}`，失败时的 `error_code` / `retryable`。非 HTML 为 `UNSUPPORTED_CONTENT`；正文超过 `max_body_bytes` 也报错。`target_status` 可空。

**Session**：SQLite 保存 `session_id`、`site_id`、`created_at`、`cooldown_until`、`consecutive_failures`、`last_success_at`、`state`。状态只有 `ready` / `needs_login` / `cooldown`。

**Job**：`queued → running ↔ needs_input → succeeded | failed`。状态转换只走 `transition_job`。`needs_input` 时带 `HumanInputRequest`：`input_request_id`、`kind`、`prompt`、可选截图。Job 只在内存，按 `job_ttl_s` 清理已结束记录。进程重启丢失 Job，这是接受的合同；调用方拿旧 `job_id` 会 400。

---

## 7. API 与错误

```
POST /v1/fetch
  入队。最多等 sync_wait_s，且只等普通完成。
  一旦进入 needs_input：立刻 202 + job_id + status + 输入提示。
  超时未完成：202 + job_id。

GET  /v1/jobs/{id}
GET  /v1/jobs                  # CLI 用来发现 needs_input
POST /v1/jobs/{id}/input       # {input_request_id, value}；过期/重复/不匹配 → 409
POST /v1/sessions              # {session_id, site_id}
GET  /v1/sessions
GET  /v1/sessions/{id}
```

API 绑 `127.0.0.1`，bearer token 由 FastAPI dependency 校验，来自 `STEALTH_FETCH_TOKEN`。

服务层：400 坏请求或 URL 不属于该站点，401 未授权，409 冷却或 input 冲突，503 队列满，500 内部错误。冷却中的会话在入队前直接 409，不创建 Job。

目标层：HTTP 200 + `ok:false`。

| 情况 | 代码 |
|---|---|
| 挑战未过 | `CHALLENGE_FAILED` |
| 硬拦截 | `BLOCKED` |
| 登录失败 / 缺凭据 | `LOGIN_REQUIRED`（带 reason，不是 500） |
| 超时 | `TIMEOUT` |
| 导航失败 | `NAVIGATION_ERROR` |
| 人工输入超时 | `HUMAN_INPUT_TIMEOUT` |
| 插件抛错 | `PLUGIN_ERROR` |
| 浏览器崩溃且重试仍失败 | `BROWSER_CRASHED` |
| 非 HTML 或正文过大 | `UNSUPPORTED_CONTENT` |
| 其他 | `INTERNAL` |

异常到错误码的映射只放在编排器的 `map_exception`。

---

## 8. 主路径

1. API 校验 token、会话、URL 域，然后入队。
2. worker 取就绪 Job，打开新 tab，导航，可选 `wait_for`。
3. Cloudflare：detect → 点击 → 等待 → 再 detect。软失败则 reload 再走一轮，仍失败为 `CHALLENGE_FAILED`。硬拦截写冷却并返回 `BLOCKED`。
4. 被动登录检查。未登录则 `login`，必要时 `ask_human`。
5. 关闭 tab，返回结果。失败打标准日志。

检测用结构信号，不用英文文案，也不把 `cf_clearance` 当成功：`cf-mitigated` 响应头、`_cf_chl_opt` / `challenge-platform` 脚本、`challenges.cloudflare.com` iframe、带挑战标记的 403/503、URL 中的 `__cf_chl_rt_tk`。表单内嵌 widget 与整页 interstitial 分开标记。

`cf_clearance` 留在 profile 里，不返回给调用方。登录检查只做被动。跳过被动检查会把掉线页当成有效内容。

---

## 9. 会话与浏览器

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

- 一个站点账号 / 一个会话 ↔ 一份 persistent profile，必须位于 `profile_root` 下。
- 拒绝系统默认 Chrome 用户目录：macOS `~/Library/Application Support/Google/Chrome`，Linux `~/.config/google-chrome`。
- 服务对每个 profile 目录持文件锁。`stealth-fetch-cli login` 同样要拿到这把锁，因此需先停服务。
- 浏览器常驻到服务进程退出。每次 fetch 新开 tab，结束后关闭。单次 fetch 有 `fetch_timeout_s` 看门狗。
- 崩溃：确认旧进程已退出后 relaunch，并自动重试一次；仍失败则 `BROWSER_CRASHED`。
- `recycle_after_fetches` 可选，默认关闭。
- 默认家宽直连。配置里可留一个可选 `proxy` 字段。

---

## 10. 配置

```yaml
host: 127.0.0.1
port: 8080
sync_wait_s: 25
profile_root: ./data/profiles
state_path: ./data/state.sqlite
proxy: null
recycle_after_fetches: null
cooldown_s: 1800
human_input_timeout_s: 180
fetch_timeout_s: 90
job_ttl_s: 3600
queue_size: 32
max_body_bytes: 5000000
headed: true
channel: chrome
```

`load_config` 解析 YAML。业务代码不读 `local` / `docker`。

---

## 11. 部署

**local（默认）**：macOS 本机 Google Chrome，窗口可见。默认路径已有 Chrome 时用 `channel="chrome"`。不要最小化窗口。不需要 VNC。

**docker**：容器内 Chrome + Xvfb。需要看屏幕时，由 entrypoint 启动 x11vnc，只绑 `127.0.0.1:5900`，必须设密码。macOS 用屏幕共享：Finder `⌘K`，`vnc://localhost:5900`。远程看屏幕走 SSH 隧道或 Tailscale。

风险：Linux 版 Chrome stable 只有 x86_64。Apple Silicon 上的 Docker 需要 amd64 模拟，性能和稳定性待验证。

CLI：

- `stealth-fetch-cli login <session_id>`：锁住该 profile，供手工登录。
- `stealth-fetch-cli input`：经 HTTP 轮询 `needs_input`，在终端提问并提交。
- `stealth-fetch-cli selftest`：对 scrapingcourse cloudflare-challenge 与 nopecha demo/cloudflare 报告通过/失败。骨架阶段只列出目标，真跑留给 Patchright 实现。

---

## 12. 如何加一个爬虫

1. 复制 `sites/_template.py`，改 `site_id`、`allowed_domains`、`min_interval_s`、`public_paths`。
2. 实现 `passive_logged_in`（返回 `LoginState`）和 `login`。需要人时调用 `ctx.ask_human`。
3. `POST /v1/sessions` 注册 `session_id` 与 `site_id`。
4. 爬虫应用用 `FetchClient.fetch`。若返回 `needs_input`，跑 `stealth-fetch-cli input` 或自己带 `input_request_id` 提交。
5. 业务解析留在爬虫应用里。

---

## 13. 测试

- 无 Chrome：用 FastAPI TestClient + FakeDriver 覆盖 YAML 配置、请求校验、点击点、fetch、未知登录态失败闭合、点击后复检、硬拦截冷却、`needs_input` 立即返回、第二 Job 排队、401、域名不匹配、会话列表、系统 profile 拒绝、`cf_clearance` 不当成功。
- 有 Chrome 后再做 local 静态页、Linux Xvfb、Docker 镜像复测。

---

## 14. 仍开放与已知限制

仍开放：

1. Docker 镜像复测，以及 Apple Silicon 上的 amd64 模拟。
2. 家宽 IP 变更后如何发现并处理。
3. 具体站点是否允许自动化，由使用方判断。

本轮接受、暂不实现：

- 请求没有幂等键。调用方超时重试会再开一次作业。
- 失败截图只留在内存，不落盘。
- 常驻 Chrome 跨自动升级后的协议不匹配，尚未做版本检测和 recycle。
- fetch 合同只覆盖打开一页。页内点击、翻页以后再加。
- 插件注册时拒绝重复 `site_id`。

---

## 15. 路线

| 阶段 | 内容 |
|---|---|
| P0 本 PR | 按评审修订的设计 + 骨架 + 假驱动测试 |
| P1 | PatchrightDriver、Cloudflare、local 跑通、Docker 复测 |
| P2 | 真实插件、登录、CLI 人工输入、一个爬虫应用接入 |
