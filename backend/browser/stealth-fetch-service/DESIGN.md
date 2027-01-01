# Stealth Fetch Service 设计

精简后的自托管抓取框架。单用户、macOS、串行。主应用只声明要哪一页；本服务用可信浏览器身份把原始结果拿回来。配套代码是可导入骨架，不是成品。

---

## 1. 目标与非目标

目标：

1. 主应用与 fetch service 分开。服务返回 `html`、`final_url`、目标站状态，以及可选截图。
2. 默认用 Patchright + 真实 Google Chrome：headed、persistent context、`no_viewport=True`、不改 UA。
3. 每个站点账号独占一份 profile。浏览器在服务进程存活期间常驻。
4. 站点差异放进插件：域名路由、登录、被动登录标记、`min_interval_s`。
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

结论：抓取身份必须由自托管的真实 Chrome 掌握。过挑战是本服务内部能力。

---

## 3. 架构

```mermaid
flowchart LR
  App[爬虫应用] -->|POST /v1/fetch| API[HTTP API]
  CLI[stealth-fetch-cli] -->|poll + input| API
  API --> Orch[Orchestrator]
  Orch --> Sess[SessionManager]
  Orch --> Plug[PluginRegistry]
  Orch --> CF[Cloudflare]
  Sess --> Drv[BrowserDriver]
  Plug --> Cred[CredentialStore]
  Drv --> Chrome[Google Chrome + profile]
```

职责：

| 组件 | 负责 |
|---|---|
| HTTP API | `POST /v1/fetch`、`GET /v1/jobs/{id}`、`POST /v1/jobs/{id}/input` |
| Orchestrator | 全局锁、作业记录、限间隔、挑战、被动登录检查、收集结果 |
| SessionManager | 每会话一份 profile、常驻浏览器、崩溃重启、冷却时间戳 |
| BrowserDriver | 启动/关闭 Chrome，导航，取 HTML / 截图 / frame。测试用 FakeDriver |
| Cloudflare | 检测挑战；软失败 reload 再试一次；硬拦截进入冷却 |
| PluginRegistry | 按 `allowed_domains` 路由；登录；被动标记 |
| CredentialStore | 按 `credential_ref` 取登录材料 |
| CLI | 发现 `needs_input`，终端提问，提交答案 |

串行模型：一把全局锁 + 内存 Job 表。同一时刻只跑一个 fetch。

---

## 4. 模块

```
src/stealth_fetch/
  models.py         # 请求/结果/会话/作业/人工输入
  errors.py         # 两层错误码
  config.py
  driver.py         # BrowserDriver、FakeDriver、PatchrightDriver stub
  cloudflare.py
  session.py        # SessionManager + 常驻浏览器
  plugins.py        # 路由、上下文、ask_human
  credentials.py    # CredentialStore + 本地 env/文件实现
  orchestrator.py   # FetchService
  api.py
  client.py         # 爬虫应用用的薄客户端
  cli.py            # stealth-fetch-cli
plugins/
  _template.py
  sample_site.py
```

核心约 10 个模块：`models` `errors` `config` `driver` `cloudflare` `session` `plugins` `credentials` `orchestrator` `api`。`client` / `cli` 是接入层。

---

## 5. 接口

```python
class BrowserDriver(Protocol):
    async def launch(self, spec: LaunchSpec) -> BrowserHandle: ...
    async def close(self, handle: BrowserHandle) -> None: ...
    async def is_alive(self, handle: BrowserHandle) -> bool: ...
    async def goto(self, handle: BrowserHandle, url: str, timeout_s: float) -> NavigationInfo: ...
    async def reload(self, handle: BrowserHandle, timeout_s: float) -> NavigationInfo: ...
    async def content(self, handle: BrowserHandle) -> str: ...
    async def screenshot(self, handle: BrowserHandle, *, clip: BBox | None = None) -> bytes: ...
    async def frames(self, handle: BrowserHandle) -> list[FrameInfo]: ...
    async def click_humanized(self, handle: BrowserHandle, point: Point, *, profile: ClickProfile) -> None: ...
    async def current_url(self, handle: BrowserHandle) -> str: ...

class SitePlugin(Protocol):
    site_id: str
    allowed_domains: tuple[str, ...]   # 路由表，含 SSO 域
    min_interval_s: float

    def passive_logged_in(self, *, final_url: str, html: str) -> bool | None: ...
    async def login(self, ctx: PluginContext) -> LoginOutcome: ...
    async def active_logged_in(...) -> bool | None: ...  # 可选，服务不调度

class PluginContext(Protocol):
    async def credentials(self) -> Credentials: ...
    async def ask_human(self, kind: Literal["text", "confirm"], prompt: str, timeout_s: float, *, screenshot_png: bytes | None = None) -> str: ...

class CredentialStore(Protocol):
    async def get(self, credential_ref: str) -> Credentials: ...
```

`ask_human` 把当前 Job 标成 `needs_input`，挂上 `HumanInputRequest`，然后等待 `POST /v1/jobs/{id}/input`，超时则 `HUMAN_INPUT_TIMEOUT`。

插件是所有者自己的代码。`allowed_domains` 只做路由，含 SSO 域。不做运行时导航拦截，也不做凭据前缀检查。

---

## 6. 数据模型

**FetchRequest**：`url`、`session_id`、`want_screenshot`、`timeout_s`。不含密码、Cookie、UA、proxy。

**FetchResult**：`ok`、`job_id`、`session_id`、`html`、`final_url`、`target_status`、可选 `screenshot_png`、失败时的 `error_code` / `retryable` / `screenshot_ref`。

**Session**：`session_id`、`account_id`、`site_id`、`user_data_dir`、`credential_ref`、`state`、`cooldown_until`。状态只有 `ready` / `needs_login` / `cooldown`。冷却就是一个时间戳。

**Job**：`running` / `needs_input` / `done` / `failed` / `expired`。`needs_input` 时带 `HumanInputRequest`：`kind`（`text`|`confirm`）、`prompt`、可选截图。

**HumanInputRequest** 不回传已提交的值。

---

## 7. API 与错误

```
POST /v1/fetch
  创建 Job，最多等 sync_wait_s。
  结束：按两层错误返回。
  未结束或 needs_input：202 + job_id。

GET /v1/jobs/{id}
POST /v1/jobs/{id}/input    body: { "value": "..." }
```

服务层 HTTP：400 坏请求，409 忙碌或冷却，503 过载，500 内部错误。

目标层：HTTP 200 + `ok:false`。代码只保留：

`CHALLENGE_FAILED` `BLOCKED` `LOGIN_REQUIRED` `TIMEOUT` `NAVIGATION_ERROR` `HUMAN_INPUT_TIMEOUT`

其余一律 `INTERNAL`。

---

## 8. 主路径

普通 fetch：

1. 全局锁。
2. 按会话取常驻浏览器；死了就 relaunch。
3. 打开 URL，处理 Cloudflare。
4. 用插件标记做被动登录检查。未登录则走 `login`，必要时 `ask_human`。
5. 返回 html / final_url / status。失败时打一张截图，写标准日志。

Cloudflare：

- 软失败：reload，再试一次，仍失败则 `CHALLENGE_FAILED`。
- 硬拦截（blocked / 1020）：不重试，写 `cooldown_until`，返回 `BLOCKED`。

`cf_clearance` 留在 profile 里，不返回给调用方。

登录检查只做被动。主动检查是插件可选钩子，服务不排程。跳过被动检查会把掉线页当成有效内容。

每个插件的 `min_interval_s` 由编排器执行。

---

## 9. 会话与浏览器

```mermaid
stateDiagram-v2
  [*] --> ready
  ready --> needs_login: 被动检查未登录
  needs_login --> ready: 登录成功
  ready --> cooldown: 硬拦截
  needs_login --> cooldown: 硬拦截
  cooldown --> ready: cooldown_until 已过
```

- 一个站点账号 / 一个会话 ↔ 一份 persistent profile，不跨站共享。
- 浏览器常驻到服务进程退出。不做空闲关闭。
- 崩溃或卡住：健康状态变 `unhealthy`，下次取用时 relaunch。
- `recycle_after_fetches` 可选，默认关闭，只为抑制内存增长。
- 默认家宽直连。配置里可留一个可选 `proxy` 字段，不做代理池，也不做出口绑定模型。

---

## 10. 配置

```yaml
host: 127.0.0.1
port: 8080
sync_wait_s: 25
profile_root: ./data/profiles
proxy: null
recycle_after_fetches: null
cooldown_s: 1800
human_input_timeout_s: 180
headed: true
channel: chrome
executable_path: null
```

业务代码不读 `local` / `docker`。部署差异只出现在 Dockerfile 和 entrypoint。

---

## 11. 部署

**local（默认）**：macOS 本机 Google Chrome，窗口可见。默认路径已有 Chrome 时用 `channel="chrome"`，不必 `patchright install chrome`。不要最小化窗口。不需要 VNC。

**docker**：容器内 Chrome + Xvfb。需要看屏幕时，由 entrypoint 启动 x11vnc，只绑 `127.0.0.1:5900`，必须设密码。macOS 用屏幕共享：Finder `⌘K`，`vnc://localhost:5900`。远程看屏幕走 SSH 隧道或 Tailscale。VNC 是部署事项，不进业务代码。

风险：Linux 版 Chrome stable 只有 x86_64。Apple Silicon 上的 Docker 需要 amd64 模拟，性能和稳定性待验证。

语言：Python。Patchright 官方绑定是 Python / Node；其他语言爬虫走 HTTP 或本仓库的 `client.py`。

---

## 12. 如何加一个爬虫

1. 复制 `plugins/_template.py`，改 `site_id`、`allowed_domains`、`min_interval_s`。
2. 实现 `passive_logged_in` 和 `login`。需要人时调用 `ctx.ask_human`。
3. 注册会话：`session_id`、`site_id`、独占 `user_data_dir`、`credential_ref`。
4. 爬虫应用用 `client.FetchClient.fetch(url, session_id)`。若返回 `needs_input`，跑 `stealth-fetch-cli` 或自己调 `submit_input`。
5. 业务解析留在爬虫应用里。

---

## 13. 测试

- 无 Chrome：请求校验、点击点、FakeDriver fetch、硬拦截冷却、人工输入、常驻与崩溃重启、域名路由、profile 独占。
- 有 Chrome 后再做 local 静态页、Linux Xvfb、Docker 镜像复测。公开挑战页只做手工回归。

---

## 14. 仍开放

1. Docker 镜像复测，以及 Apple Silicon 上的 amd64 模拟。
2. 家宽 IP 变更后如何发现并处理。
3. 具体站点是否允许自动化，由使用方判断。

---

## 15. 路线

| 阶段 | 内容 |
|---|---|
| P0 本 PR | 精简设计 + 骨架 + 假驱动测试 |
| P1 | PatchrightDriver、Cloudflare、local 跑通、Docker 复测 |
| P2 | 真实插件、登录、CLI 人工输入、一个爬虫应用接入 |

每一阶段都保持：主应用不解析挑战，fetch service 不解析业务。
