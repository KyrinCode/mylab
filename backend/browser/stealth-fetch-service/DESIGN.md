# Stealth Fetch Service 详细设计

本文是自托管「隐身抓取服务」的方案设计。配套代码是可导入的接口骨架，不是可上线实现。

实测动机见 [README.md](README.md)。第 16 节把已拍板问题和仍开放问题分开写。

---

## 1. 目标与非目标

### 1.1 目标

1. 把「拿到一份可信身份下的页面」做成独立服务。主应用只声明要什么 URL、用哪个会话、要 HTML / 截图中的哪些原始结果。
2. 默认用 Patchright + 真实 Google Chrome（headed、persistent context、`no_viewport=True`、不改 UA / 启动参数）作为浏览器驱动；驱动可替换。
3. 会话把「一个账号 ↔ 一份持久化 profile ↔ 一条固定出口」绑在一起。家宽默认直连；只有配置了代理池时才给会话绑固定代理。复用 `cf_clearance` 等站点 Cookie，但 Cookie 默认不出服务边界。
4. 站点差异（登录、被动/主动登录检查、可选抓取钩子）放到插件；插件按域名路由，声明允许域名列表，自己不做 I/O。
5. 人工输入走 Broker 抽象：本地终端、Webhook / Telegram / Web 表单。`local` 模式直接看 Mac 屏幕；`docker` 模式未知情况回退到按需远程显示。内部一律是 Job。
6. 凭据放在 fetch service 之外；请求里不出现明文密码。
7. 先做单 worker 串行，接口和锁模型按以后 N worker 设计。
8. 主应用可以用任意语言，通过 HTTP 调用。运行模式可在 `local`（macOS 本机 Chrome，窗口可见）和 `docker`（容器内 Chrome + Xvfb）之间切换。

### 1.2 非目标

- 不做业务解析、入库、去重、调度策略。这些属于主应用。
- 不把第三方打码平台（2captcha、NopeCHA 等）当作默认过挑战路径。测试站 sitekey 只能验证点击逻辑。
- 不在本阶段实现完整 Patchright 驱动、真实 Cloudflare 过关、或生产级 Broker。
- 不提供多租户 SaaS、账号池调度、或自动注册。
- 不承诺对所有 Cloudflare 配置、所有出口 IP、所有挑战类型都稳定通过。
- 不在 fetch 请求里接受调用方自定义 User-Agent、浏览器启动参数或 Cookie 回传。
- 默认不把窗口移到屏幕外。macOS `--window-position` 仍未验证。
- P1 不做插件沙箱。个人自用场景下，进程内插件加作用域限制即可。

### 1.3 设计原则如何落地

| 原则 | 落地 |
|---|---|
| 单一职责 | 主应用管业务；fetch service 管「用可信身份拿到页面」；驱动管浏览器；挑战处理器管检测与交互；插件管站点流程；Broker 管人机通道。 |
| 清晰边界 | 对外是 Job API。Cookie、profile、代理认证留在服务内。插件拿不到 Broker 的具体实现，也拿不到 vault 客户端。 |
| 依赖倒置 | `FetchOrchestrator` 依赖 `BrowserDriver`、`ChallengeHandler`、`SitePlugin`、`HumanInputBroker`、`CredentialStore`、`JobQueue`，不依赖 Patchright / Telegram / 具体 vault。 |
| 可插拔 | 驱动、挑战处理器、站点插件、Broker、凭据后端、队列后端、运行模式均可替换。 |
| 可测试 | 单元测试用 `FakeDriver` + `FakeBroker` + 内存会话存储；集成测试打本地/公开测试页，不把真实账号写进 CI。 |

---

## 2. 背景与动机（实测摘要）

2027-01-01，机房 IP、无代理、每项 2 次：

1. **Cloudflare Kitesurf**（Workers 上的 agent browser）过不了 Turnstile。`challenges.cloudflare.com` 对 Turnstile / challenge 脚本返回 403；请求带 `CF-Worker` 和 Web Bot Auth 签名头。
2. **Managed challenge**（`scrapingcourse.com/cloudflare-challenge`、`nopecha.com/demo/cloudflare`）：只有 **Patchright headed + 真实 Chrome**（`channel="chrome"`、persistent context、`no_viewport=True`、不自定义 UA / args）再加上对 Turnstile iframe 的拟人点击，2/2 通过。Patchright headless、Camoufox、CloakBrowser（闭源二进制）、SeleniumBase UC/CDP 均为 0/2。
3. 这 2/2 是在 **Linux 机器上 headed + Xvfb** 测得的，不是物理显示器。因此 Linux 上的 Xvfb 路径已有通过记录；**Docker 镜像仍需单独复测**。
4. `nopecha` / `2captcha` 的 Turnstile demo 使用测试 sitekey `3x00000000000000000000FF`，只能验证点击逻辑。
5. 已验证的点击逻辑：等待约 5s；用 `page.frames` 找到 `challenges.cloudflare.com` frame，再 `frame_element().bounding_box()`，跳过边长 &lt; 20px 的盒子；在距左边 30px、垂直居中处点击；鼠标沿二次 Bézier 走 18–28 步，步间 8–25ms 抖动，按下 60–120ms。

架构判断：

- 「怎么拿到页面」必须能控制真实 Chrome 进程、持久化 profile、出口身份，不能外包给会暴露 Worker / 机器人签名的托管浏览器。
- 过挑战是 fetch service 内部能力。主应用不应感知 iframe、点击轨迹、`cf_clearance` 或登录 Cookie。

---

## 3. 架构

### 3.1 系统上下文

```mermaid
flowchart LR
  subgraph callers [主应用 任意语言]
    App[业务抓取 / 解析 / 存储]
  end

  subgraph fetchsvc [Stealth Fetch Service]
    API[HTTP Job API]
    Orch[Fetch Orchestrator]
    Sess[Session Manager]
    Drv[Browser Driver]
    Chal[Challenge Handlers]
    Plug[Site Plugins]
    Brok[Human Input Broker]
  end

  subgraph external [外部]
    Vault[Vault / Secrets Manager]
    Chrome[Google Chrome + Profile]
    Egress[固定出口 默认家宽直连]
    Human[操作者]
    Site[目标站点]
  end

  App -->|fetch url, session_id, wait_for, returns| API
  API --> Orch
  Orch --> Sess
  Orch --> Plug
  Orch --> Chal
  Sess --> Drv
  Drv --> Chrome
  Chrome --> Egress
  Egress --> Site
  Plug -->|credential_ref| Vault
  Plug -->|ask_human| Brok
  Brok --> Human
  Orch -->|html / screenshot / job 状态| API
  API --> App
```

主应用与 fetch service 的合同：

- 入：`url`、`session_id`、等待条件、返回物种类（`html` / `screenshot`）、超时、是否敏感操作。
- 出：Job 状态；完成时给最终 URL、目标站原始状态码、HTML 和/或截图、结构化错误码、`retryable`、失败截图/trace 引用。
- 不出：解析后的业务字段、默认情况下的 Cookie、账号密码。

### 3.2 服务内部

```mermaid
flowchart TB
  API[FastAPI 路由]
  Q[Job Queue]
  W[Worker 当前 N=1]
  O[Fetch Orchestrator]
  RL[Per-site Rate Limiter]
  SM[Session Manager]
  LK[Per-session Lock]
  CD[Cooldown]
  WP[Warm Browser Pool]
  PS[Profile Store]
  DR[BrowserDriver]
  CH[ChallengeHandler 链]
  PG[Plugin Registry]
  BR[HumanInputBroker]
  CR[CredentialStore]
  OB[Trace / Structured Log]

  API --> Q
  Q --> W
  W --> O
  O --> RL
  O --> SM
  SM --> LK
  SM --> CD
  SM --> WP
  SM --> PS
  WP --> DR
  O --> CH
  O --> PG
  PG --> BR
  PG --> CR
  O --> OB
```

### 3.3 运行模式

```mermaid
flowchart LR
  Cfg[runtime.mode]
  Local[local: macOS 本机 Google Chrome 窗口可见]
  Docker[docker: 容器内 Chrome + Xvfb]
  VNC[VNC 按需打开]
  NoVNC[可选 noVNC]

  Cfg -->|默认| Local
  Cfg --> Docker
  Docker --> VNC
  VNC --> NoVNC
```

### 3.4 组件职责

| 组件 | 负责 | 不负责 |
|---|---|---|
| HTTP Job API | 校验请求、创建 Job、同步等待或 202 轮询、按两层错误模型返回 | 开浏览器、点挑战 |
| Job Queue + Worker | 串行取出 Job、超时、把 `needs_input` 暴露给查询接口 | 业务优先级策略 |
| Fetch Orchestrator | 限流 → 锁会话 → 取保温浏览器 → 校验域名 → 导航 → 挑战 → 被动登录检查 → 必要时登录 → 收集返回物 | 站点 DOM 细节、人工通道细节 |
| Session Manager | profile / 出口绑定、锁、冷却、保温池、被动/主动登录检查调度、登录后立刻落盘 | 解析页面 |
| Browser Driver | 按运行模式启动 headed Chrome，导航，取 HTML / 截图 / 内部 Cookie / frame 几何，报告进程是否还活着 | 判断「这是不是 Cloudflare」 |
| Challenge Handler | 区分软失败与硬拦截，软失败可重试，硬拦截不重试 | 登录、读 vault |
| Site Plugin | 声明 `allowed_domains`、登录流、被动标记、主动检查页、可选 fetch 钩子 | 自己发 Telegram、自己读密码文件、访问其他插件的凭据或 profile |
| Human Input Broker | 把 `HumanInputRequest` 送到人，取回一次性输入 | 理解站点业务 |
| Credential Store | 按 `credential_ref` 取出登录材料 | 出现在 FetchRequest 里 |
| Observability | 结构化日志、失败截图、trace | 记录 OTP、密码、Cookie 值 |

---

## 4. 模块布局

```
backend/browser/stealth-fetch-service/
  README.md
  DESIGN.md
  pyproject.toml
  Dockerfile
  config.example.yaml
  .gitignore
  deploy/
    entrypoint.sh
  plugins/
    sample_site.py
  src/stealth_fetch/
    models.py              # FetchRequest / FetchResult / Session / Job / HumanInput*
    errors.py              # 服务层 / 目标层错误码
    config.py              # RunMode、debug.return_cookies 等
    protocols.py
    orchestrator.py
    api/app.py
    driver/fake.py
    driver/patchright_driver.py
    challenge/cloudflare.py
    session/manager.py
    session/browser_pool.py
    queue/memory.py
    plugin/registry.py
    plugin/scope.py
    plugin/context.py
    remote_display.py
    broker/terminal.py
    broker/fake.py
    credentials/memory.py
    observability/trace.py
  tests/
    test_skeleton.py
```

---

## 5. 关键接口

以下签名与骨架代码一致。实现阶段可以加字段，但不应把 Patchright 类型泄漏到 Orchestrator。

### 5.1 BrowserDriver

```python
class BrowserDriver(Protocol):
    name: str

    async def launch(self, spec: LaunchSpec) -> BrowserHandle: ...
    async def close(self, handle: BrowserHandle) -> None: ...
    async def goto(self, handle: BrowserHandle, url: str, timeout_s: float) -> NavigationInfo: ...
    async def content(self, handle: BrowserHandle) -> str: ...
    async def screenshot(self, handle: BrowserHandle, *, clip: BBox | None = None) -> bytes: ...
    async def cookies(self, handle: BrowserHandle) -> list[Cookie]: ...
    async def frames(self, handle: BrowserHandle) -> list[FrameInfo]: ...
    async def click_humanized(self, handle: BrowserHandle, point: Point, *, profile: ClickProfile) -> None: ...
    async def current_url(self, handle: BrowserHandle) -> str: ...
    async def is_alive(self, handle: BrowserHandle) -> bool: ...
```

`LaunchSpec` 携带：`user_data_dir`、可选 `proxy`、`headed=True`、`channel="chrome"` 或 `executable_path`、`no_viewport=True`、`run_mode`。`cookies()` 只给服务内部做健康观察和调试开关，不进入默认 FetchResult。

浏览器在 fetch service 进程存活期间保持常驻。服务是专用进程，不用时由所有者自己停掉或再拉起，**不做空闲超时自动关闭**。`BrowserPool` 按 `session_id` 复用 persistent context：

- 健康状态为 `healthy` / `unhealthy` / `relaunching`；
- `is_alive` 为假，或被标成 `unhealthy`（崩溃或卡住）时自动 relaunch；
- `browser.recycle_after_fetches` 可选，默认关闭；只有需要抑制内存增长时才设为正整数；
- 取用和归还仍受每会话锁保护；
- 服务停止时 `close_all`。

`local` 模式驱动本机已安装的 Google Chrome，窗口可见。`docker` 模式在容器内对 Xvfb 启动 headed Chrome。两种模式都不默认追加 `--window-position`。

### 5.2 ChallengeHandler

```python
class ChallengeHandler(Protocol):
    vendor: str

    async def detect(self, driver: BrowserDriver, handle: BrowserHandle) -> ChallengeDetection | None: ...

    async def resolve(
        self,
        driver: BrowserDriver,
        handle: BrowserHandle,
        detection: ChallengeDetection,
        ctx: ChallengeContext,
    ) -> ChallengeOutcome: ...
```

`ChallengeDetection.fail_kind` / `ChallengeOutcome.fail_kind`：

- `soft`：挑战在超时内没解开。编排器等待后 reload，默认再试 1 次。
- `hard`：页面出现 `Sorry, you have been blocked`、`1020` 等硬拦截。不重试，会话和出口进入 cooldown，并通知所有者。

### 5.3 SitePlugin

```python
class SitePlugin(Protocol):
    site_id: str
    allowed_domains: tuple[str, ...]
    credential_prefixes: tuple[str, ...]

    def matches(self, url: str) -> bool: ...
    def allows_navigation(self, url: str) -> bool: ...

    def passive_logged_in(self, *, final_url: str, html: str) -> bool | None:
        """零额外流量。根据登录跳转 URL、登录表单和插件声明的选择器/标记判断。"""

    async def is_logged_in(self, driver: BrowserDriver, handle: BrowserHandle) -> bool:
        """主动检查：访问账户页。只在空闲超过 N 分钟或敏感操作前调用。"""

    async def login(self, ctx: PluginContext) -> LoginOutcome: ...
    async def before_fetch(self, ctx: PluginContext, request: FetchRequest) -> None: ...
    async def after_fetch(self, ctx: PluginContext, result: FetchResult) -> FetchResult: ...
```

每次 fetch 的结果都做被动检查。跳过检查的风险是：把已掉线页面当成有效内容返回给主应用。因此 `passive_login_check` 不能关。

主动检查会产生额外流量，只在：

- 距上次成功或上次主动检查已超过 `idle_active_check_minutes`（默认 30）；
- 或 `FetchRequest.sensitive=true`。

首次成功前不做主动检查，避免每次冷启动都多打一枪。

插件按域名路由。注册表把 host pattern 映射到插件。每个插件声明 `allowed_domains`，而不是只写一个 host，以便覆盖 SSO / 登录跳转（例如业务域之外的 `accounts.google.com`）。作用域规则：

- 请求 URL 的 host 必须落在该会话插件的 `allowed_domains` 内，否则服务层 400 `DOMAIN_NOT_ALLOWED`；
- 导航结束后的最终 URL 若离开允许列表，目标层 `DOMAIN_ESCAPE`；
- `challenges.cloudflare.com` 作为挑战基础设施由服务放行，不要求每个插件自己声明；
- 插件只能读取自己的 `credential_prefixes` 下的引用，也只能使用绑到自己 `site_id` 的会话和 profile；
- P1 使用进程内插件 + 上述作用域检查，不做子进程沙箱。

### 5.4 PluginContext

```python
class PluginContext(Protocol):
    session: Session
    driver: BrowserDriver
    handle: BrowserHandle

    async def credentials(self) -> Credentials: ...
    async def ask_human(
        self,
        kind: HumanInputKind,
        prompt: str,
        timeout_s: float,
        *,
        attachment: HumanAttachment | None = None,
        choices: tuple[str, ...] | None = None,
    ) -> HumanInputResponse: ...
    async def totp_code(self) -> str | None: ...
    async def email_code(self, *, since: datetime, pattern: str) -> str | None: ...
```

`ask_human` 会把当前 Job 标成 `needs_input`，并挂上 `HumanInputRequest`。本地串行使用时，同步接口可以一直等到输入完成，效果上像阻塞等待。

### 5.5 HumanInputBroker

```python
class HumanInputBroker(Protocol):
    async def request(self, req: HumanInputRequest) -> HumanInputResponse: ...
    async def notify(self, notice: HumanNotice) -> None: ...
```

硬拦截进入 cooldown 时，用 `notify` 告诉所有者，而不是再自动重试。

### 5.6 CredentialStore / SessionStore / JobQueue / RateLimiter

```python
class CredentialStore(Protocol):
    async def get(self, credential_ref: str) -> Credentials: ...

class SessionStore(Protocol):
    async def get(self, session_id: str) -> Session: ...
    async def save(self, session: Session) -> None: ...

class JobQueue(Protocol):
    async def enqueue(self, job: Job) -> str: ...
    async def dequeue(self) -> Job: ...
    async def complete(self, job_id: str, result: FetchResult) -> None: ...

class RateLimiter(Protocol):
    async def acquire(self, site_id: str) -> None: ...
```

家宽出口被站点看到的是所有者自己的住宅 IP。按站点限流是硬需求，避免把这个 IP 打脏。

---

## 6. 数据模型

### 6.1 FetchRequest

| 字段 | 类型 | 说明 |
|---|---|---|
| `url` | str | 目标 URL |
| `session_id` | str | 已注册会话 |
| `wait_for` | `WaitFor` | `none` / `load` / `network_idle` / `selector` / `challenge_cleared` |
| `wait_selector` | str \| None | `wait_for=selector` 时必填 |
| `returns` | list[`html` \| `screenshot`] | 默认 `["html"]`。不含 `cookies` |
| `timeout_s` | float | 含挑战与等待，不含人工输入 |
| `idempotency_key` | str \| None | 主应用重试用 |
| `trace` | bool | 是否强制保留成功截图；失败总是截图 |
| `sensitive` | bool | 为 true 时先做主动登录检查 |

明确不包含：密码、OTP、Cookie、自定义 UA、自定义 Chrome args、代理 URL。

### 6.2 FetchResult

| 字段 | 类型 | 说明 |
|---|---|---|
| `ok` | bool | |
| `job_id` | str | |
| `trace_id` | str | |
| `session_id` | str | |
| `final_url` | str \| None | |
| `html` | str \| None | |
| `screenshot_png` | bytes \| None | |
| `screenshot_ref` | str \| None | 失败截图引用 |
| `trace_ref` | str \| None | 失败 trace 引用 |
| `cookies` | list[Cookie] \| None | 仅当 `debug.return_cookies=true` |
| `error_code` | ErrorCode \| None | |
| `error_message` | str \| None | 不含秘密 |
| `retryable` | bool | 主应用是否宜重试 |
| `target_status` | int \| None | 目标站原始 HTTP 状态 |
| `challenge_vendor` | str \| None | |
| `elapsed_ms` | int | |

### 6.3 Job

内部一切 fetch / login 都是 Job。

| 字段 | 说明 |
|---|---|
| `job_id` | |
| `request` | FetchRequest |
| `trace_id` | |
| `state` | `running` / `needs_input` / `done` / `failed` / `expired` |
| `result` | 完成或失败后的 FetchResult |
| `human_input` | `needs_input` 时的 HumanInputRequest |
| `created_at` / `updated_at` | |

```mermaid
stateDiagram-v2
  [*] --> running: 入队并开始执行
  running --> needs_input: 插件或挑战要求人工
  needs_input --> running: 收到一次性输入
  needs_input --> expired: 人工超时
  running --> done: 目标页成功返回
  running --> failed: 目标层失败或服务层失败
  running --> expired: 作业总超时
```

### 6.4 Session

| 字段 | 说明 |
|---|---|
| `session_id` | 稳定 id |
| `account_id` | 业务账号标识 |
| `site_id` | 对应插件 |
| `user_data_dir` | 该站点账号独占的 Chrome profile 路径，不得与其他会话或其他站点共享 |
| `proxy` | 可选。默认 `null`，表示本机当前出口 |
| `credential_ref` / `totp_ref` / `imap_ref` | 凭据引用 |
| `state` | 见第 9 节 |
| `last_ok_at` / `last_active_check_at` / `last_health_at` / `last_used_at` | |
| `fetch_count` | 当前保温 context 已完成的 fetch 次数 |
| `cooldown_until` | 硬拦截后的冷却截止时间 |
| `cf_clearance_present` | 只记录有无，不把值写入日志 |

绑定不变量：

- **一个站点账号 / 一个会话 ↔ 一份 persistent profile**。不跨站点、不跨会话共享。
- **一会话 ↔ 一固定出口**。默认出口是家宽直连。若以后配置代理池，给会话选定代理后不得在同一 profile 上换出口。

家宽 IP 可能因运营商动态分配而变化；一旦发现出口变了，应视为身份变化，重新评估 `cf_clearance`，必要时冷却或重建会话。

### 6.5 HumanInputRequest / HumanInputResponse

`HumanInputRequest`：`request_id`、`job_id`、`session_id`、`kind`、`prompt`、`timeout_s`、`attachment`、`choices`、`created_at`。

`HumanInputResponse`：`request_id`、`value`（一次性）、`choice_id`、`confirmed`、`timed_out`、`rejected`。

### 6.6 两层错误模型

**服务层**：请求没能被正常受理或服务自身不可用。用 HTTP 状态表达，不伪装成目标站结果。

| HTTP | 代码 | 含义 |
|---|---|---|
| 400 | `INVALID_REQUEST` / `SESSION_NOT_FOUND` / `DOMAIN_NOT_ALLOWED` | 坏请求或 URL 不在插件允许域 |
| 409 | `SESSION_LOCKED` / `SESSION_COOLDOWN` | 会话忙、等人工、或冷却中 |
| 503 | `OVERLOADED` / `RATE_LIMITED` / `CREDENTIAL_UNAVAILABLE` | 过载、限流、vault 不可用 |
| 500 | `INTERNAL` | 内部错误 |

**目标层**：服务已经代表调用方访问了目标，但没拿到可用页面。HTTP 200，body 里 `ok:false`，并带 `error_code`、`retryable`、`target_status`、失败截图/trace 引用。

| 代码 | 默认可重试 | 含义 |
|---|---|---|
| `CHALLENGE_FAILED` | 是，但服务内部已对软失败重试过 1 次 | 挑战未解开 |
| `BLOCKED` | 否 | 硬拦截 |
| `LOGIN_REQUIRED` | 否 | 需要登录且未自动恢复 |
| `LOGIN_FAILED` | 否 | |
| `TIMEOUT` | 是 | |
| `NAVIGATION_ERROR` | 是 | DNS / TLS / 导航失败 |
| `DOMAIN_ESCAPE` | 否 | 导航离开插件允许域 |
| `CHALLENGE_UNSUPPORTED` | 否 | |
| `HUMAN_INPUT_TIMEOUT` / `HUMAN_INPUT_REJECTED` | 否 | |
| `DRIVER_FAILED` | 是，一次 | 浏览器崩溃 |
| `SESSION_UNHEALTHY` | 否 | |

---

## 7. 对外 API

内部一律创建 Job。

```
POST /v1/jobs
  body: FetchRequest
  返回: { job_id, state }

GET /v1/jobs/{job_id}
  返回: { job_id, state, result?, human_input? }
  state=needs_input 时带 HumanInputRequest，不含已提交的秘密值。

POST /v1/fetch
  同步便利接口。
  行为: 创建 Job，最多等待 server.sync_wait_s。
  若在时限内结束: 按两层错误模型返回 FetchResult。
  若仍在 running 或 needs_input: HTTP 202 + { job_id, state, human_input? }，由调用方轮询。
  本地串行、TerminalBroker 场景下，可以把 sync_wait_s 配大，效果上接近一直等到结束。

POST /v1/sessions
GET /v1/sessions/{session_id}
POST /v1/sessions/{session_id}/login
POST /v1/human-input/{request_id}
GET /healthz
```

Cookie 不出现在上述默认响应里。调试时打开 `debug.return_cookies`，仍不得写日志。

---

## 8. 主序列

### 8.1 普通 fetch，途中遇到 Cloudflare managed challenge

```mermaid
sequenceDiagram
  participant App as 主应用
  participant API as Fetch API
  participant W as Worker
  participant O as Orchestrator
  participant S as Session Manager
  participant D as PatchrightDriver
  participant C as CloudflareHandler

  App->>API: POST /v1/fetch
  API->>W: enqueue Job
  W->>O: run
  O->>S: lock(session_id)
  S->>D: 复用或拉起保温 Chrome
  O->>D: goto(url)
  O->>C: detect
  alt 硬拦截
    C-->>O: BLOCKED
    O->>S: cooldown + notify owner
    O-->>API: 200 ok=false BLOCKED
  else 软挑战
    C->>D: humanized click
    C->>D: wait challenge_cleared
    opt 软失败
      O->>D: wait + reload
      O->>C: 再试 1 次
    end
  end
  O->>O: 被动登录检查
  O->>D: content / screenshot
  O->>S: 归还保温浏览器, unlock, persist profile
  API-->>App: html
```

若 profile 里已有未过期的 `cf_clearance`，`detect` 为空，直接取内容。

### 8.2 登录，OTP 经 Broker，Job 进入 needs_input

```mermaid
sequenceDiagram
  participant App as 主应用
  participant API as Job API
  participant O as Orchestrator
  participant P as SitePlugin
  participant B as HumanInputBroker
  participant H as 操作者

  App->>API: POST /v1/fetch
  API->>O: Job running
  O->>P: passive_logged_in
  P-->>O: false
  O->>P: login(ctx)
  P->>B: ask_human(kind=otp)
  O->>API: Job needs_input
  alt 同步等待未超时
    B->>H: 提示输入 OTP
    H-->>B: 一次性代码
    B-->>P: HumanInputResponse
    P-->>O: LoginOutcome ok
    O->>O: 重新打开目标 URL 并再做被动检查
    API-->>App: 200 FetchResult
  else 超过 sync_wait_s
    API-->>App: 202 + job_id
    App->>API: GET /v1/jobs/{job_id}
    API-->>App: needs_input + HumanInputRequest
  end
```

本地串行可以把 `sync_wait_s` 配大，TerminalBroker 下接近阻塞等待。

### 8.3 会话过期后重新登录

```mermaid
sequenceDiagram
  participant O as Orchestrator
  participant P as SitePlugin
  participant S as Session Manager

  O->>S: lock
  O->>P: 对本次结果做被动检查
  alt 被动检查判定已登录
    O-->>O: 返回内容
  else 被动检查判定掉线或跳到登录页
    S->>S: state=expired
    alt auto_relogin
      S->>P: login
      P-->>S: ok
      S->>S: 保存 profile
      O->>O: 重新打开原 URL
    else
      O-->>O: 200 LOGIN_REQUIRED
    end
  end
```

空闲超过 N 分钟，或 `sensitive=true` 时，在导航业务 URL 之前先做主动检查（访问账户页）。

---

## 9. 会话状态机

```mermaid
stateDiagram-v2
  [*] --> registered: 注册会话
  registered --> launching: 首次使用
  launching --> ready: Chrome + profile 可用
  launching --> unhealthy: 启动失败
  ready --> busy: 获得会话锁，开始 fetch
  busy --> ready: fetch 成功
  busy --> challenging: 检测到软挑战
  challenging --> busy: 挑战解除
  challenging --> awaiting_human: 自动失败且允许人工
  challenging --> cooldown: 硬拦截
  challenging --> ready: 软失败且重试耗尽，返回 CHALLENGE_FAILED
  busy --> expired: 被动或主动检查未登录
  expired --> logging_in: auto_relogin
  expired --> ready: 拒绝自动登录，返回 LOGIN_REQUIRED
  logging_in --> awaiting_human: 需要 OTP / 扫码 / 确认
  awaiting_human --> logging_in: 收到输入
  awaiting_human --> unhealthy: 超时或取消
  logging_in --> ready: 登录成功并落盘
  logging_in --> unhealthy: 登录失败
  cooldown --> ready: 冷却结束
  unhealthy --> launching: 人工修复后重试
  ready --> closed: 停用
  cooldown --> closed: 停用
  unhealthy --> closed: 停用
```

约束：

- 同一时刻一个 session 最多一个 Chrome 进程。该进程可在 fetch 之间保温，但锁仍按会话互斥。
- `awaiting_human` 仍持有锁；对应 Job 为 `needs_input`。
- `cooldown` 期间普通 fetch 返回服务层 409 `SESSION_COOLDOWN`。冷却同时作用于该会话绑定的出口，避免立刻再撞硬拦截。
- 进程崩溃后，启动时把进行中状态扫回 `unhealthy` 或 `ready`。

---

## 10. 并发模型

第一期：

- 进程内一个 asyncio worker。
- 全局同时只跑一个浏览器任务。
- 会话锁仍然要实现。保温中的 Chrome 也不能被第二个任务同时使用。
- 本地 `local` 模式窗口可见，单 worker 也避免多个 Chrome 窗口抢焦点。
- 每个会话的 persistent context 在服务进程存活期间保持常驻，不因空闲自动关闭。

以后扩到 N 时，同一 `session_id` 仍必须互斥，限流按 `site_id` 跨 worker 共享。

---

## 11. 挑战处理细节（Cloudflare）

默认 `ClickProfile`：

| 参数 | 值 |
|---|---|
| 导航后等待 | ~5s |
| frame 识别 | `page.frames` 中 URL 含 `challenges.cloudflare.com` |
| 盒子 | `frame_element().bounding_box()`，宽或高 &lt; 20px 则跳过 |
| 点击点 | 盒子左缘 + 30px，垂直居中 |
| 轨迹 | 二次 Bézier，18–28 步 |
| 步间抖动 | 8–25ms |
| 按下时长 | 60–120ms |

失败分类（已拍板）：

- **软失败**：超时仍停在挑战页，或找不到合格 iframe 且页面仍像挑战。等待后 reload，默认再试 1 次。
- **硬拦截**：`Sorry, you have been blocked`、`1020` 等。不重试，会话/出口进入 cooldown，通知所有者。
- 挑战域 403：按硬拦截处理，不要盲目重试。对应 Kitesurf 那类失败。

Headless 不作为自动回退。

---

## 12. 配置

```yaml
server:
  host: 127.0.0.1
  port: 8080
  public_base_url: http://127.0.0.1:8080
  sync_wait_s: 25

runtime:
  mode: local                 # local | docker
  display: ":99"              # docker 模式
  worker_count: 1
  data_dir: ./data
  hide_window: false          # macOS 移出屏幕未验证，保持关闭

browser:
  driver: patchright
  channel: chrome
  executable_path: null
  headed: true
  no_viewport: true
  chrome_args_policy: patchright_default_only
  recycle_after_fetches: null   # 默认关闭

sessions:
  auto_relogin: true
  passive_login_check: true
  idle_active_check_minutes: 30
  profile_root: ./data/profiles
  cooldown_s: 1800
  one_profile_per_session: true

challenge:
  soft_fail_retries: 1
  soft_fail_wait_s: 3

human_input:
  broker: terminal
  default_timeout_s: 180

remote_display:
  vnc_enabled: false
  novnc_enabled: false
  bind_host: 127.0.0.1
  vnc_port: 5900
  novnc_port: 6080
  password_required: true
  view_only_default: true
  auto_stop_s: 300
  remote_access: ssh_or_tailscale

egress:
  proxy_pool_enabled: false

rate_limit:
  default_per_minute: 6
  per_site: {}

debug:
  return_cookies: false
```

启动时校验：必须 headed；禁止自定义 UA；`worker_count>1` 第一期拒绝；`runtime.mode` 只能是 `local` 或 `docker`；`hide_window` 必须为 false；`passive_login_check` 必须为 true；`one_profile_per_session` 必须为 true；远程显示必须绑定 `127.0.0.1` 且要求密码；`local` 模式不得启用 VNC / noVNC。

---

## 13. 部署

所有者主要在 macOS 上跑。配置用 `runtime.mode` 在两种模式间切换。

### 13.1 `local`：macOS 本机（开发/调试默认）

- 驱动系统已安装的 Google Chrome，窗口可见。
- 默认路径已有 Chrome stable 时，用 `channel="chrome"`，不必 `patchright install chrome`；否则设 `executable_path`。
- **不要最小化窗口**。后台节流可能让挑战脚本或点击时序失败。
- 不默认加 `--window-position`。该做法仍未验证，也和 Patchright「不追加自定义 args」冲突。
- Broker 默认 `TerminalBroker`。
- 出口默认就是这台 Mac 的家宽住宅 IP，不配代理。
- **不需要 VNC**。窗口就在 Mac 屏幕上，直接看、直接点。

### 13.2 `docker`：容器内 Chrome + Xvfb

- 镜像安装 Google Chrome stable、Xvfb、Python 运行时。
- Chrome 以 headed 方式连容器内 `DISPLAY`。
- 需要看屏幕时，在容器内对 Xvfb 启动 x11vnc，端口只发布到 `127.0.0.1:5900`。
- macOS 用系统自带的屏幕共享连接：Finder `⌘K`，地址 `vnc://localhost:5900`。
- 必须设置密码。VNC 服务支持时默认 view-only，要操作浏览器需显式切到 control。
- 默认关闭，需要人工介入时按需启动，结束后或超过 `remote_display.auto_stop_s` 后停掉。
- 远程访问走 SSH tunnel 或 Tailscale，不把端口暴露到公网。
- noVNC 只作为可选入口，供手机或其他设备用浏览器查看，默认关闭。
- Linux 主机上的 headed + Xvfb 已有 2/2 通过记录。Docker 镜像的文件系统、字体、GPU/软件渲染与那次实验环境不同，**镜像仍需单独复测**。

### 13.3 Apple Silicon 与 Chrome 架构风险

- Google Chrome stable 的 Linux 构建是 **x86_64 only**。
- 在 Apple Silicon 的 Docker 里跑该镜像，需要 Rosetta / `linux/amd64` 模拟，性能和稳定性要单独验证。
- arm64 Chromium 可以原生跑，但不是 real Chrome，通过率可能下降，不能当作默认 stealth 身份。

### 13.4 语言选择

推荐 **Python + FastAPI**。Patchright 官方绑定是 Python 与 Node；本服务的难点在浏览器、IMAP、TOTP、显示管理。其他语言主应用走 HTTP。

---

## 14. 可观测性与安全

- 日志 JSON 化：`trace_id`、`job_id`、`session_id`、`site_id`、`error_code`、耗时。禁止写密码、OTP、Cookie 值、代理密码。
- 每次失败保存截图与最终 URL，并在 FetchResult 里给 `screenshot_ref` / `trace_ref`。
- Cookie 是凭据，默认不出服务边界。`cf_clearance` 绑定 IP + UA + TLS 指纹，主应用拿去用普通 HTTP 客户端会失败，还可能污染会话。
- Profile 目录权限收紧。
- 按站点限流。家宽 IP 被打脏会影响所有者自己上网，不只是这一次抓取。
- 硬拦截后通知所有者，并进入 cooldown。
- 远程显示能看到已登录浏览器和 OTP 输入，按第 13.2 节的绑定、密码、view-only、按需启停执行。
- 每个会话独占一份 profile，目录权限收紧。

---

## 15. 测试策略

### 15.1 单元测试（无 Chrome）

- 请求校验：拒绝密码和 `returns=cookies`。
- 配置：默认 `local`；拒绝 headless、旧模式名、`hide_window=true`。
- 两层错误：`SESSION_LOCKED` → 409；`BLOCKED` → 目标层 200。
- FakeDriver 编排返回 HTML，且默认 `cookies is None`。
- Cloudflare 点击点；硬拦截进入 cooldown 且不重试。
- 示例插件 OTP 路径。
- 连续两次 fetch 复用同一常驻浏览器；崩溃后自动 relaunch。
- 按域名路由到插件；越权 URL 返回 `DOMAIN_NOT_ALLOWED`。
- 两份会话不得共用同一 `user_data_dir`。
- 远程显示默认关闭、绑定本机、要求密码、view-only。

### 15.2 集成测试

- `local`：本机 Chrome 打开静态页。
- Linux Xvfb：已有 managed challenge 通过记录，仍要在目标机器复测。
- Docker 镜像：单独复测，不从 Linux 裸机 Xvfb 直接外推。
- Apple Silicon 上的 amd64 模拟：单独记录性能和通过率。
- 公开挑战页只做手工或夜间回归。

### 15.3 本骨架的测试

`tests/test_skeleton.py` 覆盖导入、配置默认值、错误分层、假驱动 fetch、硬拦截冷却、OTP 插件、浏览器常驻与崩溃重启、域名路由、profile 独占和远程显示默认策略。

---

## 16. 风险与问题状态

### 16.1 已拍板

1. **运行模式（已解决）**  
   所有者主要在 macOS 上跑。配置提供 `local` 与 `docker` 两种模式。`local` 驱动本机 Google Chrome，窗口可见，作为开发/调试默认，不需要 VNC。`docker` 在容器内跑 Chrome + Xvfb，需要看屏幕时按需开 VNC。  
   依据：日常开发需要看见窗口；无人值守或隔离时再用容器。  
   补充事实：原先 2/2 是在 Linux 机器上 headed + Xvfb 测得的，不是物理显示器。Linux Xvfb 路径已有通过记录；Docker 镜像仍需单独复测。  
   风险：Linux 版 Google Chrome stable 只有 x86_64。Apple Silicon 上的 Docker 需要 Rosetta/amd64 模拟，性能和稳定性待验证。arm64 Chromium 能原生跑，但不是 real Chrome，通过率可能下降。  
   macOS `--window-position` 仍未验证，记录在案，默认不加。

2. **出口（已解决）**  
   在家用 Mac 上跑已经是住宅 IP，默认不配代理。若以后配置代理池，仍遵守「一会话 ↔ 一固定出口」。  
   依据：当前使用场景就是本机家宽；换代理反而破坏 `cf_clearance` 绑定。  
   风险：家宽 IP 可能动态变化；抓取过猛会把所有者自己的住宅 IP 打脏。必须做按站点限流。

3. **错误合同（已解决）**  
   分两层。服务层问题用 HTTP 状态：400 坏请求、409 会话锁定/忙碌/冷却、503 过载、500 内部错误。目标层结果返回 HTTP 200 + `ok:false` + 错误码（`CHALLENGE_FAILED`、`BLOCKED`、`LOGIN_REQUIRED`、`TIMEOUT`、`NAVIGATION_ERROR` 等）、`retryable`、目标站原始状态、失败截图/trace 引用。  
   依据：调用方需要区分「服务没接住」和「目标站没给出可用页」。

4. **人工输入与等待（已解决）**  
   内部一律是 Job，状态为 `running` / `needs_input` / `done` / `failed` / `expired`。同步便利接口最多等到可配置时限，否则返回 202 + `job_id` 供轮询；`needs_input` 时带上 `HumanInputRequest`。本地串行可以把等待配长，效果上接近阻塞等到结束。  
   依据：人工输入可能持续数分钟，不能把所有调用方都堵在一条 HTTP 连接上；本地调试又需要简单的同步体验。

5. **Cookie 回传（已解决）**  
   默认不向主应用返回 Cookie。只保留默认关闭的调试开关。  
   依据：`cf_clearance` 绑定 IP + UA + TLS 指纹，普通 HTTP 客户端会失败，还可能污染会话；登录 Cookie 本身就是凭据，必须留在 fetch service 边界内。

6. **挑战失败策略（已解决）**  
   软失败（超时仍未解开）→ 等待并 reload，默认再试 1 次。硬拦截（`Sorry, you have been blocked` / `1020` 等）→ 不重试，会话和出口进入 cooldown，并通知所有者。  
   依据：软失败可能是时序问题；硬拦截再试只会加重对出口和账号的伤害。

7. **登录检查频率（已解决）**  
   每次 fetch 的结果都做被动检查：是否跳到登录 URL、是否出现插件声明的登录表单/选择器标记。这不增加额外流量。主动检查（访问账户页）只在会话空闲超过 N 分钟，或敏感操作之前做。  
   依据：每次都打开账户页会放大流量。  
   风险：若跳过被动检查，可能把已掉线页面当成有效内容静默返回。因此被动检查不能关。

8. **浏览器生命周期（已解决，本次修订）**  
   浏览器在 fetch service 进程存活期间常驻。服务是专用进程，不用时由所有者自己停掉或再启动。取消空闲超时自动关闭。保留崩溃/卡住检测与自动 relaunch，并维护 `healthy` / `unhealthy` / `relaunching` 状态。按 N 次 fetch 回收改为可选，默认关闭，只作为抑制内存增长的配置开关。每会话锁仍然生效。  
   依据：空闲关闭会丢掉热状态；服务本身已经由所有者控制启停。

9. **插件隔离（已确认）**  
   维持现稿：按域名路由、`allowed_domains`、作用域凭据。插件只能拿自己的 credential ref 和自己的会话/profile；导航离开允许域会被拒绝或标记。个人自用场景下，进程内插件加作用域限制足够，P1 不做沙箱。  
   依据：所有者确认当前写法可以接受。

10. **远程显示（已解决，本次修订）**  
    `local` 模式完全不需要 VNC，窗口就在 Mac 屏幕上。`docker` 模式在容器内对 Xvfb 跑 x11vnc，端口只发布到 `127.0.0.1`，必须设密码，macOS 用系统屏幕共享连接（Finder `⌘K`，`vnc://localhost:5900`）。noVNC 改为可选，只在需要用手机或其他设备的浏览器查看时打开，默认关闭。VNC 服务支持时默认 view-only；按需启停；远程访问走 SSH tunnel 或 Tailscale。配置从 `novnc` 改名为通用的 `remote_display`，下面分 vnc / novnc 选项。  
    依据：本机调试直接看窗口；容器场景优先用系统 VNC 客户端，而不是先上 noVNC。

11. **Profile 归属（已解决）**  
    每个站点账号（每个会话）独占一份 persistent profile，不跨站点共享。  
    依据：跨站共享会把 Cookie、登录态和指纹搅在一起，也破坏「一会话一身份」。

### 16.2 仍开放

1. **法律与站点条款**：具体站点是否允许自动化，由使用方判断。
2. **Camoufox / 云浏览器**：何时值得再测？
3. **Kitesurf 类托管浏览器**：是否在驱动层明确拒绝带 Worker / Bot Auth 特征的远程浏览器？
4. **Docker 镜像复测、Apple Silicon amd64 模拟、家宽 IP 变更检测**：已记录为风险，需要后续实验数据。
5. **远程显示操作是否录像**：安全默认已定，录像仍可后议。

---

## 17. 分阶段路线

| 阶段 | 内容 | 完成标准 |
|---|---|---|
| P0 本 PR | 设计文档 + 接口骨架 + 假驱动测试 | 文档可评审；`pytest` 通过 |
| P1 驱动与挑战 | PatchrightDriver、Cloudflare 软/硬失败、保温池、`local` 与 `docker` 模式、Docker 镜像复测 | 在目标部署形态下记录通过率；连续 fetch 复用同一 context |
| P2 会话 | 每会话独占 profile 落盘、默认家宽出口、可选固定代理、锁、被动/主动登录检查、cooldown、`cf_clearance` 复用 | 第二次 fetch 不再点挑战（在有效期内） |
| P3 插件与登录 | 按域名路由、允许域与凭据作用域、一个真实自有账号站点、CredentialStore、TerminalBroker、TOTP 捷径、Job `needs_input` | 登录后能抓需登录页；越权域被拒绝 |
| P4 远程人工 | Webhook 或 Telegram、失败截图、docker 模式按需 VNC（本机绑定、密码、默认只读），noVNC 可选 | 超过 `sync_wait_s` 后可轮询并提交输入 |
| P5 多 worker | N&gt;1、按会话互斥、按站点限流 | 两会话并行、同会话仍串行 |

---

## 18. 骨架与设计的对应关系

骨架已跟上本次拍板：`RunMode`、`Job`、两层错误码、默认不回传 Cookie、硬拦截 cooldown、被动登录检查、配置默认 `local`、服务存活期间常驻的浏览器池、按域名路由与作用域、每会话独占 profile、`remote_display` 默认策略。

骨架未实现：真 Chrome、真挑战点击与 reload 重试、完整 FastAPI 进程、真实 vault、真实 Telegram、家宽 IP 变更检测、真正拉起 VNC / noVNC 进程。这些留到 P1–P4。
