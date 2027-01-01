# Stealth Fetch Service 详细设计

本文是自托管「隐身抓取服务」的方案设计，供评审讨论。配套代码是可导入的接口骨架，不是可上线实现。

实测动机见 [README.md](README.md)。下文把已验证事实和待验证假设分开写。

---

## 1. 目标与非目标

### 1.1 目标

1. 把「拿到一份可信身份下的页面」做成独立服务。主应用只声明要什么 URL、用哪个会话、要 HTML / 截图 / Cookie 中的哪些原始结果。
2. 默认用 Patchright + 真实 Google Chrome（headed、persistent context、`no_viewport=True`、不改 UA / 启动参数）作为浏览器驱动；驱动可替换。
3. 会话把「一个账号 ↔ 一份持久化 profile ↔ 一条固定出口代理」绑在一起，复用 `cf_clearance` 等站点 Cookie。
4. 站点差异（登录、是否已登录、可选抓取钩子）放到插件；插件声明需要人工输入，自己不做 I/O。
5. 人工输入走 Broker 抽象：本地终端、Webhook / Telegram / Web 表单，以及未知情况回退到 noVNC。
6. 凭据放在 fetch service 之外；请求里不出现明文密码。
7. 先做单 worker 串行，接口和锁模型按以后 N worker 设计。
8. 主应用可以用任意语言，通过 HTTP（或队列）调用。

### 1.2 非目标

- 不做业务解析、入库、去重、调度策略。这些属于主应用。
- 不把第三方打码平台（2captcha、NopeCHA 等）当作默认过挑战路径。测试站 sitekey 只能验证点击逻辑。
- 不在本阶段实现完整 Patchright 驱动、真实 Cloudflare 过关、或生产级 Broker。
- 不提供多租户 SaaS、账号池调度、或自动注册。
- 不承诺对所有 Cloudflare 配置、所有出口 IP、所有挑战类型都稳定通过。
- 不在 fetch 请求里接受调用方自定义 User-Agent 或浏览器启动参数（这会破坏身份一致性）。

### 1.3 设计原则如何落地

| 原则 | 落地 |
|---|---|
| 单一职责 | 主应用管业务；fetch service 管「用可信身份拿到页面」；驱动管浏览器；挑战处理器管检测与交互；插件管站点流程；Broker 管人机通道。 |
| 清晰边界 | 对外只有 Fetch API 与少量会话管理 API。内部模块只通过 Protocol 协作。插件拿不到 Broker 的具体实现，也拿不到 vault 客户端。 |
| 依赖倒置 | `FetchOrchestrator` 依赖 `BrowserDriver`、`ChallengeHandler`、`SitePlugin`、`HumanInputBroker`、`CredentialStore`、`TaskQueue`，不依赖 Patchright / Telegram / 具体 vault。 |
| 可插拔 | 驱动、挑战处理器、站点插件、Broker、凭据后端、队列后端均可替换。 |
| 可测试 | 单元测试用 `FakeDriver` + `FakeBroker` + 内存会话存储；集成测试打本地/公开测试页，不把真实账号写进 CI。 |

---

## 2. 背景与动机（实测摘要）

2027-01-01，机房 IP、无代理、每项 2 次：

1. **Cloudflare Kitesurf**（Workers 上的 agent browser）过不了 Turnstile。`challenges.cloudflare.com` 对 Turnstile / challenge 脚本返回 403；请求带 `CF-Worker` 和 Web Bot Auth 签名头。云端「托管浏览器」身份本身会被挑战域拒绝。
2. **Managed challenge**（`scrapingcourse.com/cloudflare-challenge`、`nopecha.com/demo/cloudflare`）：只有 **Patchright headed + 真实 Chrome**（`channel="chrome"`、persistent context、`no_viewport=True`、不自定义 UA / args）再加上对 Turnstile iframe 的拟人点击，2/2 通过。Patchright headless、Camoufox、CloakBrowser（闭源二进制）、SeleniumBase UC/CDP 均为 0/2。
3. `nopecha` / `2captcha` 的 Turnstile demo 使用测试 sitekey `3x00000000000000000000FF`，只能验证点击逻辑，不能当作真实 managed challenge 的通过证据。
4. 已验证的点击逻辑：等待约 5s；用 `page.frames` 找到 `challenges.cloudflare.com` frame，再 `frame_element().bounding_box()`，跳过边长 &lt; 20px 的盒子；在距左边 30px、垂直居中处点击；鼠标沿二次 Bézier 走 18–28 步，步间 8–25ms 抖动，按下 60–120ms。

这些结果支持两条架构判断：

- 「怎么拿到页面」必须能控制真实 Chrome 进程、持久化 profile、出口 IP，不能外包给会暴露 Worker / 机器人签名的托管浏览器。
- 过挑战是 fetch service 内部能力，主应用不应感知 iframe、点击轨迹或 `cf_clearance`。

尚未验证、必须在后续实验里补的假设见第 16 节：Xvfb 下 headed Chrome 是否仍能 2/2；住宅代理绑定后的通过率；长时间复用 profile 后 `cf_clearance` 的有效期。

---

## 3. 架构

### 3.1 系统上下文

```mermaid
flowchart LR
  subgraph callers [主应用 任意语言]
    App[业务抓取 / 解析 / 存储]
  end

  subgraph fetchsvc [Stealth Fetch Service]
    API[HTTP / Queue API]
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
    Proxy[固定出口代理]
    Human[操作者]
    Site[目标站点]
  end

  App -->|fetch url, session_id, wait_for, return| API
  API --> Orch
  Orch --> Sess
  Orch --> Plug
  Orch --> Chal
  Sess --> Drv
  Drv --> Chrome
  Chrome --> Proxy
  Proxy --> Site
  Plug -->|credential_ref| Vault
  Plug -->|ask_human| Brok
  Brok --> Human
  Orch -->|html / screenshot / cookies| API
  API --> App
```

主应用与 fetch service 的合同：

- 入：`url`、`session_id`、等待条件、返回物种类、超时。
- 出：最终 URL、HTTP 语义状态（能拿到的话）、HTML 和/或截图和/或 Cookie、结构化错误码、trace id。
- 不出：解析后的业务字段、选择器抽取结果、账号密码。

### 3.2 服务内部

```mermaid
flowchart TB
  API[FastAPI 路由]
  Q[Task Queue]
  W[Worker 当前 N=1]
  O[Fetch Orchestrator]
  RL[Per-site Rate Limiter]
  SM[Session Manager]
  LK[Per-session Lock]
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
  SM --> PS
  SM --> DR
  O --> CH
  O --> PG
  PG --> BR
  PG --> CR
  O --> OB
```

### 3.3 组件职责

| 组件 | 负责 | 不负责 |
|---|---|---|
| HTTP / Queue API | 校验请求、入队、查询任务、返回原始结果 | 开浏览器、点挑战 |
| Task Queue + Worker | 串行取出任务、超时、有限重试 | 业务优先级策略（可由主应用在入队前做） |
| Fetch Orchestrator | 一次 fetch 的状态推进：限流 → 锁会话 → 健康检查 → 导航 → 挑战 → 可选登录 → 收集返回物 | 站点 DOM 细节、人工通道细节 |
| Session Manager | profile / 代理 / 插件绑定、锁、健康检查、登录后立刻落盘 | 解析页面 |
| Browser Driver | 按会话启动/复用 headed Chrome，导航，取 HTML / 截图 / Cookie / frame 几何 | 判断「这是不是 Cloudflare」 |
| Challenge Handler | 检测某厂商挑战并尝试自动解除 | 登录、读 vault |
| Site Plugin | 登录流、是否已登录、可选 fetch 钩子、把人工选择映射成坐标 | 自己发 Telegram、自己读密码文件 |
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
    entrypoint.sh          # Xvfb + 可选 noVNC + 服务进程
  plugins/
    sample_site.py         # 示例插件，演示 ask_human，不访问真实站点
  src/stealth_fetch/
    __init__.py
    models.py              # FetchRequest / FetchResult / Session / HumanInput*
    errors.py              # ErrorCode 与 FetchError
    config.py              # 配置 schema
    protocols.py           # 全部 Protocol
    orchestrator.py        # 一次 fetch 的编排（骨架）
    api/app.py             # FastAPI 草图；无 FastAPI 时仍可导入包
    driver/base.py
    driver/fake.py         # 测试用
    driver/patchright_driver.py
    challenge/base.py
    challenge/cloudflare.py
    session/manager.py
    session/store.py
    queue/memory.py
    plugin/registry.py
    plugin/context.py
    broker/terminal.py
    broker/fake.py
    credentials/memory.py
    observability/trace.py
  tests/
    test_skeleton.py
```

站点插件放在实验目录的 `plugins/`，由配置里的 `plugin_paths` 加载。fetch service 核心不 `import` 具体站点。

---

## 5. 关键接口

以下签名与骨架代码一致。实现阶段可以加字段，但不应把 Patchright 类型泄漏到 Orchestrator。

### 5.1 BrowserDriver

```python
class BrowserDriver(Protocol):
    name: str

    async def launch(self, spec: LaunchSpec) -> BrowserHandle:
        """按会话启动 headed 持久化上下文。禁止在此注入自定义 UA。"""

    async def close(self, handle: BrowserHandle) -> None: ...

    async def goto(self, handle: BrowserHandle, url: str, timeout_s: float) -> NavigationInfo: ...

    async def content(self, handle: BrowserHandle) -> str: ...

    async def screenshot(self, handle: BrowserHandle, *, clip: BBox | None = None) -> bytes: ...

    async def cookies(self, handle: BrowserHandle) -> list[Cookie]: ...

    async def frames(self, handle: BrowserHandle) -> list[FrameInfo]: ...

    async def click_humanized(self, handle: BrowserHandle, point: Point, *, profile: ClickProfile) -> None: ...

    async def current_url(self, handle: BrowserHandle) -> str: ...
```

`LaunchSpec` 固定携带：`user_data_dir`、`proxy`、`headed=True`、`channel="chrome"` 或 `executable_path`、`no_viewport=True`。窗口位置由部署模式决定（见第 13 节），不由调用方传入。

默认实现：`PatchrightDriver`。备选：`CamoufoxDriver`（实测 managed challenge 0/2，仅作对照）、`CdpDriver`、未来的 cloud browser driver（必须先证明挑战域不拒绝其身份）。

`FakeDriver` 在内存里返回预设 HTML / frame 盒子，供单元测试走完整编排。

### 5.2 ChallengeHandler

```python
class ChallengeHandler(Protocol):
    vendor: str

    async def detect(self, driver: BrowserDriver, handle: BrowserHandle) -> ChallengeDetection | None:
        """未检测到返回 None。检测必须只读，不点击。"""

    async def resolve(
        self,
        driver: BrowserDriver,
        handle: BrowserHandle,
        detection: ChallengeDetection,
        ctx: ChallengeContext,
    ) -> ChallengeOutcome: ...
```

编排器按注册顺序询问 handler。第一个 `detect` 命中的负责 `resolve`。全部未命中则视为无挑战。

默认链：`CloudflareChallengeHandler`。它识别：

- URL / frame 属于 `challenges.cloudflare.com`
- 页面标题或正文中的 managed challenge 特征（实现阶段再固化选择器，避免把易变 DOM 写进合同）
- Turnstile iframe 的 bounding box

自动路径只做已验证的拟人点击。失败则：

1. 若配置允许人工接管，经 Broker 发 `kind=confirm` 或回退 noVNC；
2. 否则返回 `CHALLENGE_FAILED`。

其他厂商（DataDome、Akamai、PerimeterX）以新 handler 插入，不改 Orchestrator。

`ChallengeContext` 提供：剩余超时、trace、可选的 `ask_human`（挑战阶段默认不向人要 OTP；人工接管是「请在 noVNC 里完成」或「确认已手动点过」）。

### 5.3 SitePlugin

```python
class SitePlugin(Protocol):
    site_id: str
    origins: tuple[str, ...]

    def matches(self, url: str) -> bool: ...

    async def is_logged_in(self, driver: BrowserDriver, handle: BrowserHandle) -> bool: ...

    async def login(self, ctx: PluginContext) -> LoginOutcome:
        """只通过 ctx 要凭据、要人工输入、操作当前 driver。禁止自行做网络 I/O 到 Broker。"""

    async def before_fetch(self, ctx: PluginContext, request: FetchRequest) -> None: ...

    async def after_fetch(self, ctx: PluginContext, result: FetchResult) -> FetchResult: ...
```

`before_fetch` / `after_fetch` 默认空操作。`after_fetch` 只允许做「是否仍像已登录页」这类与身份有关的检查，不允许把 HTML 解析成业务对象后替换返回值。若插件认为会话已掉线，应让编排器走重新登录，而不是自己再抓一遍业务数据。

### 5.4 PluginContext

```python
class PluginContext(Protocol):
    session: Session
    driver: BrowserDriver
    handle: BrowserHandle

    async def credentials(self) -> Credentials:
        """按 session.credential_ref 向 CredentialStore 取一次。插件不得记录返回值。"""

    async def ask_human(
        self,
        kind: HumanInputKind,
        prompt: str,
        timeout_s: float,
        *,
        attachment: HumanAttachment | None = None,
        choices: tuple[str, ...] | None = None,
    ) -> HumanInputResponse: ...

    async def totp_code(self) -> str | None:
        """若该账号配置了 TOTP secret 的 credential_ref，由服务端用 pyotp 生成。否则返回 None。"""

    async def email_code(self, *, since: datetime, pattern: str) -> str | None:
        """若配置了 IMAP 邮箱引用，由服务端取信。插件只提供匹配规则。"""
```

`ask_human` 的 `kind`：`otp` | `sms` | `text` | `choice` | `image` | `confirm`。

插件声明需要哪种输入，并提供 prompt / 截图 / 选项。坐标点击仍由插件在拿到 `choice` 之后自己做：Broker 不理解页面布局。

### 5.5 HumanInputBroker

```python
class HumanInputBroker(Protocol):
    async def request(self, req: HumanInputRequest) -> HumanInputResponse: ...

    async def notify(self, notice: HumanNotice) -> None:
        """设备确认类：只通知，不等待输入。编排器随后轮询 is_logged_in。"""
```

适配器：

| 适配器 | 用途 |
|---|---|
| `TerminalBroker` | 本地开发，stdin 读入 |
| `WebhookBroker` | 服务器：POST 到主应用或值班系统，再收回调 |
| `TelegramBroker` | 服务器：发消息/图片，等回复 |
| `WebFormBroker` | 服务器：一次性表单链接 |
| `NoVncFallbackBroker` | 未知挑战或上述通道无法表达时，通知人打开该会话的 noVNC |

人工输入规则：

- 与会话锁绑定：等待期间该 session 不能开始另一次 fetch。
- 超时返回 `HUMAN_INPUT_TIMEOUT`，释放锁，不把半登录 profile 标成健康。
- 输入一次性使用，不写日志、不写 trace 附件文件名以外的内容。
- 登录成功后立刻 `storage_state` / 关闭并保留 user_data_dir，再把会话标为 `ready`。

图像类流程：

1. 插件或挑战处理器提供裁剪后的截图（例如验证码图、二维码）。
2. Broker 把图发给人。
3. 若是选择题，人回复选项 id，插件映射到坐标再点。
4. 若是二维码登录，人用手机扫码；插件或编排器轮询 `is_logged_in`，同时 Broker 只发 `confirm`「扫码完成后回复」。
5. 若无法归类，升级到 noVNC，人直接操作该 Xvfb display 上的 Chrome。

可自动捷径（仍由服务端执行，插件只声明「我接受 TOTP / 邮箱码」）：

- 自有账号 TOTP：`pyotp`，secret 来自 vault。
- 邮箱验证码：IMAP，邮箱授权码来自 vault。

这两条捷径失败时再降级到 `ask_human`。

### 5.6 CredentialStore

```python
class CredentialStore(Protocol):
    async def get(self, credential_ref: str) -> Credentials: ...
```

`credential_ref` 是 vault 路径或 secrets manager 的 key，不是密码本身。`FetchRequest` 禁止出现 `password`、`otp`、`cookie` 字段。

开发期可用环境变量后端，但变量名只能指向 ref 的解析方式，示例配置里不放真实秘密。

### 5.7 SessionStore / TaskQueue / RateLimiter

```python
class SessionStore(Protocol):
    async def get(self, session_id: str) -> Session: ...
    async def save(self, session: Session) -> None: ...

class TaskQueue(Protocol):
    async def enqueue(self, task: FetchTask) -> str: ...
    async def dequeue(self) -> FetchTask: ...
    async def complete(self, task_id: str, result: FetchResult) -> None: ...

class RateLimiter(Protocol):
    async def acquire(self, site_id: str) -> None: ...
```

第一期：内存队列 + 单 worker。接口保留 `task_id`，以便以后换成 Redis / NATS 和多 worker。多 worker 时，同一 `session_id` 仍必须互斥；不同 session 才可以并行，且每个 session 仍绑定自己的 profile 与代理。

### 5.8 Clock

测试注入假时钟，避免 `sleep(5)` 让单元测试变慢。挑战处理器的「等待约 5s」通过 Clock，而不是直接 `asyncio.sleep`。

---

## 6. 数据模型

### 6.1 FetchRequest

| 字段 | 类型 | 说明 |
|---|---|---|
| `url` | str | 目标 URL |
| `session_id` | str | 使用哪一个已注册会话 |
| `wait_for` | `WaitFor` | `none` / `load` / `network_idle` / `selector` / `challenge_cleared` |
| `wait_selector` | str \| None | `wait_for=selector` 时必填 |
| `returns` | list[`html` \| `screenshot` \| `cookies`] | 默认 `["html"]` |
| `timeout_s` | float | 含挑战与等待，不含人工输入；人工输入用独立超时 |
| `idempotency_key` | str \| None | 主应用重试用 |
| `trace` | bool | 是否强制保留成功截图；失败总是截图 |

明确不包含：密码、OTP、自定义 UA、自定义 Chrome args、代理 URL（代理属于会话，防止一次请求换出口导致 `cf_clearance` 失效）。

### 6.2 FetchResult

| 字段 | 类型 | 说明 |
|---|---|---|
| `ok` | bool | |
| `task_id` | str | |
| `trace_id` | str | |
| `session_id` | str | |
| `final_url` | str \| None | |
| `html` | str \| None | |
| `screenshot_png` | bytes \| None | API 层可改为对象存储引用 |
| `cookies` | list[Cookie] \| None | 默认不回传；仅当 `returns` 包含 `cookies` |
| `error_code` | ErrorCode \| None | |
| `error_message` | str \| None | 不含秘密 |
| `challenge_vendor` | str \| None | 若本次遇到挑战 |
| `elapsed_ms` | int | |

### 6.3 Session

| 字段 | 说明 |
|---|---|
| `session_id` | 稳定 id |
| `account_id` | 业务账号标识，不是用户名 |
| `site_id` | 对应插件 |
| `user_data_dir` | Chrome profile 路径 |
| `proxy` | 固定出口：scheme / host / port / 认证 ref |
| `credential_ref` | 登录材料引用 |
| `totp_ref` | 可选 |
| `imap_ref` | 可选 |
| `state` | 见第 9 节状态机 |
| `last_health_at` | |
| `last_ok_at` | |
| `cf_clearance_present` | 健康检查时是否看到该 Cookie；不把值写入日志 |

绑定不变量：**改代理等于新会话**。不允许在旧 profile 上换出口 IP 后继续假装同一身份。

### 6.4 HumanInputRequest / HumanInputResponse

`HumanInputRequest`：`request_id`、`session_id`、`kind`、`prompt`、`timeout_s`、`attachment`（截图 bytes 或内部路径）、`choices`、`created_at`。

`HumanInputResponse`：`request_id`、`value`（一次性）、`choice_id`、`confirmed`、`timed_out`。

Broker 适配器负责传输；Orchestrator 负责把 `value` 交给正在等待的插件调用栈，然后立刻丢弃。

### 6.5 错误码

| 代码 | 含义 | 主应用是否宜重试 |
|---|---|---|
| `INVALID_REQUEST` | 缺字段、未知 return 类型 | 否 |
| `SESSION_NOT_FOUND` | | 否 |
| `SESSION_LOCKED` | 同会话已有任务或正在等人工 | 是，退避 |
| `SESSION_UNHEALTHY` | 健康检查失败且自动重登失败 | 否，先人工 |
| `RATE_LIMITED` | 站点级限流 | 是，按 Retry-After |
| `NAVIGATION_TIMEOUT` | | 是，有限次 |
| `NAVIGATION_FAILED` | DNS / 代理 / TLS | 视原因 |
| `CHALLENGE_DETECTED` | 仅用于中间状态；最终应变成成功或失败 | — |
| `CHALLENGE_FAILED` | 自动解除失败且未人工接管成功 | 谨慎，避免打爆挑战 |
| `CHALLENGE_UNSUPPORTED` | 检测到未知厂商 | 否 |
| `LOGIN_REQUIRED` | 需要登录但会话不允许自动登录 | 否 |
| `LOGIN_FAILED` | | 否 |
| `HUMAN_INPUT_TIMEOUT` | | 否，需人重新发起 |
| `HUMAN_INPUT_REJECTED` | 人取消 | 否 |
| `CREDENTIAL_UNAVAILABLE` | vault 失败 | 是，基础设施恢复后 |
| `DRIVER_FAILED` | Chrome 崩溃 | 是，一次 |
| `TIMEOUT` | 总超时 | 是，有限次 |
| `INTERNAL` | | 是，有限次 |

HTTP 映射建议：4xx 用于调用方错误与不可重试的会话状态，429 用于限流与锁冲突，503 用于驱动/vault，200 且 `ok=false` 也可用于「任务完成但抓取失败」——这一点列入开放问题，需和主应用约定。本设计倾向：**同步等待的 `POST /v1/fetch` 在任务结束后一律 200，用 `ok` + `error_code` 表达抓取结果**；只有请求本身不合法才 4xx。这样主应用不必区分「HTTP 失败」和「挑战失败」。

---

## 7. 对外 API

第一期同时提供同步等待和任务查询，内部一律入队，由单 worker 执行。

```
POST /v1/fetch
  body: FetchRequest
  行为: 入队并等待该任务结束（受 timeout_s + 人工超时上限约束）
  返回: FetchResult

POST /v1/tasks
  body: FetchRequest
  返回: { task_id }

GET /v1/tasks/{task_id}
  返回: { status, result? }

POST /v1/sessions
  注册会话：session_id, account_id, site_id, proxy, credential_ref, ...
  不接收密码。

GET /v1/sessions/{session_id}
  返回状态，不含 Cookie 值。

POST /v1/sessions/{session_id}/login
  显式登录。fetch 路径上若健康检查发现未登录且配置允许，也可触发同一流程。

POST /v1/human-input/{request_id}
  仅 WebForm / Webhook 回调使用。body 为一次性输入。

GET /healthz
```

其他语言主应用只依赖上述 JSON。不提供各语言 SDK 作为第一期范围。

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
  API->>W: enqueue
  W->>O: run
  O->>S: lock(session_id)
  S->>D: launch persistent Chrome
  O->>D: goto(url)
  O->>C: detect
  C-->>O: turnstile iframe
  C->>D: wait ~5s
  C->>D: frames + bounding_box, skip <20px
  C->>D: humanized click (Bézier)
  C->>D: wait challenge_cleared
  O->>D: content / screenshot / cookies
  O->>S: unlock, persist profile
  O-->>API: FetchResult ok
  API-->>App: html
```

若 profile 里已有未过期的 `cf_clearance`，`detect` 为空，直接取内容。这是会话复用的主要收益。

### 8.2 登录，OTP 经 Broker

```mermaid
sequenceDiagram
  participant App as 主应用
  participant O as Orchestrator
  participant P as SitePlugin
  participant V as CredentialStore
  participant B as HumanInputBroker
  participant H as 操作者
  participant S as Session Manager

  App->>O: fetch 或显式 login
  O->>P: is_logged_in
  P-->>O: false
  O->>S: state=logging_in
  O->>P: login(ctx)
  P->>V: ctx.credentials()
  V-->>P: username/password
  P->>P: 填写并提交
  P->>B: ctx.ask_human(kind=otp, timeout)
  Note over O,S: 会话锁保持，state=awaiting_human
  B->>H: 提示输入 OTP
  H-->>B: 一次性代码
  B-->>P: HumanInputResponse
  P->>P: 填入 OTP
  P->>P: is_logged_in
  P-->>O: LoginOutcome ok
  O->>S: 立即保存 profile, state=ready
  O->>O: 继续原来的 fetch
```

若配置了 TOTP ref，插件先 `ctx.totp_code()`，成功则不打扰人。

### 8.3 会话过期后重新登录

```mermaid
sequenceDiagram
  participant O as Orchestrator
  participant P as SitePlugin
  participant S as Session Manager

  O->>S: lock + health check
  S->>P: is_logged_in
  P-->>S: false
  S->>S: state=expired
  alt auto_relogin 开启
    S->>S: state=logging_in
    S->>P: login
    P-->>S: ok
    S->>S: 保存 profile, state=ready
    S-->>O: 继续 fetch
  else 关闭
    S-->>O: LOGIN_REQUIRED
  end
```

健康检查不只看 Cookie 是否存在：有的站点 Cookie 还在但服务端会话已失效。因此 `is_logged_in` 必须由插件做一次轻量页面或接口探测，且该探测本身也走同一 driver / 同一代理。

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
  busy --> challenging: 检测到挑战
  challenging --> busy: 挑战解除
  challenging --> awaiting_human: 自动失败且允许人工
  challenging --> unhealthy: 挑战失败
  busy --> expired: 健康检查未登录
  expired --> logging_in: auto_relogin
  expired --> ready: 拒绝自动登录，返回 LOGIN_REQUIRED
  logging_in --> awaiting_human: 需要 OTP / 扫码 / 确认
  awaiting_human --> logging_in: 收到输入
  awaiting_human --> unhealthy: 超时或取消
  logging_in --> ready: 登录成功并落盘
  logging_in --> unhealthy: 登录失败
  unhealthy --> launching: 人工修复后重试
  ready --> closed: 停用
  unhealthy --> closed: 停用
```

约束：

- 同一时刻一个 session 最多一个 Chrome 进程。
- `awaiting_human` 仍持有锁。
- `unhealthy` 的会话拒绝普通 fetch，只接受修复 / 重新登录。
- 进程崩溃后，启动时把 `busy` / `challenging` / `logging_in` / `awaiting_human` 扫回 `unhealthy` 或 `ready`（若 profile 仍能通过健康检查）。崩溃恢复策略列入开放问题。

---

## 10. 并发模型

第一期：

- 进程内一个 asyncio worker。
- 全局同时只跑一个浏览器任务。这样最容易保证 headed Chrome、Xvfb、人工接管不互相抢显示。
- 会话锁仍然要实现，因为登录 API、健康检查、fetch 可能从不同入口进来。

以后扩到 N：

- N 个 worker，每个 worker 独占一个 display 或至少独占一个 Chrome user_data_dir。
- 调度器保证同一 `session_id` 不会被两个 worker 同时拿到。
- 队列按 `session_id` 做亲和或加分布式锁。
- 限流仍按 `site_id`，跨 worker 共享。

Chrome 很重。N 的上限先按内存测，而不是先按 CPU。本设计不在第一期做浏览器池预热；每次任务 `launch_persistent_context`，结束后 `close`，让 profile 落盘。若启动成本成为瓶颈，再单独立项做「会话级浏览器保温」，保温时仍禁止第二任务进入同一 profile。

---

## 11. 挑战处理细节（Cloudflare）

默认 `ClickProfile`（来自已验证逻辑，实现时应做成配置，便于复测）：

| 参数 | 值 |
|---|---|
| 导航后等待 | ~5s |
| frame 识别 | `page.frames` 中 URL 含 `challenges.cloudflare.com` |
| 盒子 | `frame_element().bounding_box()`，宽或高 &lt; 20px 则跳过 |
| 点击点 | 盒子左缘 + 30px，垂直居中 |
| 轨迹 | 二次 Bézier，18–28 步 |
| 步间抖动 | 8–25ms |
| 按下时长 | 60–120ms |

检测与点击都通过 `BrowserDriver`，这样 FakeDriver 可以在单元测试里返回一个 65×65 的假盒子，断言点击坐标，而无需真 Chrome。

失败分类：

- 找不到合格 iframe：可能已通过，或页面结构变了。再读一次页面，若仍像挑战则 `CHALLENGE_FAILED`。
- 点击后仍停在挑战页：可再试 1 次（次数可配），然后失败或转人工。
- 挑战域 403：身份或出口被拒绝，不要盲目重试。对应 Kitesurf 那类失败。

Headless 不作为自动回退。实测 Patchright headless 为 0/2。

---

## 12. 配置

`config.example.yaml` 对应的 schema：

```yaml
server:
  host: 127.0.0.1
  port: 8080
  public_base_url: http://127.0.0.1:8080

runtime:
  mode: linux_xvfb          # linux_xvfb | macos_offscreen | headed_debug
  display: ":99"
  worker_count: 1           # 第一期固定为 1
  data_dir: ./data

browser:
  driver: patchright
  channel: chrome           # 默认路径已有 Chrome stable 时不必 patchright install chrome
  executable_path: null     # 非默认安装路径时填写
  headed: true
  no_viewport: true
  chrome_args_policy: patchright_default_only

sessions:
  auto_relogin: true
  health_check_on_fetch: true
  profile_root: ./data/profiles

queue:
  backend: memory
  max_retries: 1
  default_timeout_s: 60

human_input:
  broker: terminal          # terminal | webhook | telegram | web_form
  default_timeout_s: 180
  novnc_enabled: false
  novnc_url: null

credentials:
  backend: env              # env | vault | file_ref
  # 只放后端地址，不放秘密

rate_limit:
  default_per_minute: 6
  per_site: {}

observability:
  log_level: info
  screenshot_on_failure: true
  trace_dir: ./data/traces
```

启动时校验：`headed` 必须为 true；禁止配置自定义 UA；`worker_count>1` 在第一期直接拒绝并提示尚未实现。

---

## 13. 部署

### 13.1 Linux 服务器（Docker）

镜像内安装：

- Google Chrome stable
- Xvfb
- 可选 x11vnc + noVNC
- Python 运行时与本服务

进程模型：entrypoint 启动 Xvfb，再启动服务。Chrome 以 headed 方式连 `DISPLAY`。

若本机默认路径已有 Google Chrome stable，使用 `channel="chrome"` 即可，不必再执行 `patchright install chrome`。若 Chrome 不在默认路径，设置 `executable_path`。

noVNC 默认关闭。打开时必须绑定内网或加认证，因为它等于把已登录浏览器交给能打开该 URL 的人。

### 13.2 本地 macOS

- 使用本机已安装的 Google Chrome。
- 窗口移到屏幕外：`--window-position=-2400,-2400` 一类参数需谨慎。Patchright 最佳实践是不追加自定义 args。更稳妥的做法是：开发时直接 headed 可见；若必须藏窗口，把「屏幕外位置」做成部署模式的显式选项，并单独回归挑战通过率。
- **不要最小化窗口**。后台节流可能让挑战脚本或点击时序失败。
- Broker 用 `TerminalBroker`。

屏幕外窗口与「不追加自定义 args」之间有张力，列入开放问题。第一期 macOS 开发模式默认窗口可见。

### 13.3 语言选择

推荐 **Python + FastAPI**（或同等的 ASGI 框架）：

- Patchright 官方绑定是 Python 与 Node。本服务的难点在浏览器、IMAP、TOTP、图像裁剪、进程与显示管理，Python 生态更直接。
- FastAPI 与 Pydantic 能把第 6 节的数据模型直接变成 HTTP 合同。
- 主应用若是 Go / Rust / TypeScript，走 HTTP 即可，不必共享内存或 FFI。

Node 作为备选：若主应用团队只维护 TypeScript，可以用 Patchright Node + 同类分层。本实验骨架用 Python，避免两套官方绑定同时铺开。

---

## 14. 可观测性与安全

- 日志 JSON 化：`trace_id`、`task_id`、`session_id`、`site_id`、`error_code`、耗时。禁止写密码、OTP、Cookie 值、代理密码、页面里的个人数据。
- 每次失败保存截图与最终 URL；成功默认不保存 HTML 到磁盘（主应用已经拿到）。
- 人工输入只在内存中传递。
- Profile 目录权限收紧；备份 profile 等于备份已登录会话。
- 管理 API 与 fetch API 在第一期可同端口，但注册会话、打开 noVNC 应能加独立 token。
- 按站点限流，避免挑战失败后的紧密重试。
- 依赖与镜像版本钉扎，Chrome 大版本升级要重跑挑战回归。

---

## 15. 测试策略

### 15.1 单元测试（无 Chrome）

- 请求校验、错误码、配置拒绝 headless / 自定义 UA。
- Orchestrator + FakeDriver：无挑战直接返回 HTML。
- FakeDriver 给出 Cloudflare frame 盒子，断言 Cloudflare handler 选择点击点（左+30，垂直居中），并跳过 &lt;20px 盒子。
- 会话锁：第二次 fetch 得到 `SESSION_LOCKED`。
- 插件 `ask_human` 走到 FakeBroker；超时变成 `HUMAN_INPUT_TIMEOUT`。
- 凭据只通过 ref 获取；构造带 password 的请求应失败。
- 日志过滤器：人为把 OTP 放进异常消息，断言输出被剥掉。

### 15.2 集成测试（有显示 / 有 Chrome 的机器）

- 本地静态页：确认 PatchrightDriver 能 launch、取 HTML、关浏览器、profile 目录被创建。
- 公开 managed challenge 页：作为**手工或夜间**回归，不作为每次 PR 的门禁。记录通过次数，沿用「每项至少 2 次」。
- Turnstile 测试 sitekey 页：只断言点击逻辑被执行，不断言「反爬已绕过」。
- 示例插件 + TerminalBroker：在假登录页上走 OTP。

### 15.3 本骨架的测试

`tests/test_skeleton.py` 只验证：包可导入、模型可构造、FakeDriver 编排能返回 HTML、示例插件与 TerminalBroker 可实例化。

---

## 16. 风险与开放问题

请评审时优先拍板这些点：

1. **Xvfb 通过率**：已通过的 2/2 是否在真实显示器上测的？Docker + Xvfb 必须单独复测，不能从「headed」直接外推。
2. **出口 IP**：实测是机房 IP、无代理。生产若改住宅代理，`cf_clearance` 与 IP 绑定，会话模型是否坚持「一账号一固定出口」？
3. **HTTP 合同**：抓取失败用 HTTP 200 + `ok=false`，还是用 409/422/502？
4. **同步 `POST /v1/fetch` 是否要等人工输入**：等待可能长达数分钟。是否强制走 `/v1/tasks`？
5. **macOS 藏窗口**：屏幕外 `--window-position` 与 Patchright「不追加自定义 args」冲突时，优先哪边？
6. **浏览器保温**：第一期每次 launch/close 是否可接受？
7. **挑战失败重试次数**：重试可能降低账号或 IP 声誉。默认 0 还是 1？
8. **Cookie 回传**：主应用若拿走 Cookie 自己再用 HTTP 客户端请求，很容易因 TLS / HTTP2 指纹不一致而失效。是否默认禁止 `returns=cookies`，只允许调试开关？
9. **插件加载**：进程内 Python 插件足够，还是要隔离到子进程？
10. **noVNC 安全**：谁可以打开、是否一次性链接、操作是否录像。
11. **健康检查频率**：每次 fetch 都打开站点做 `is_logged_in`，会放大流量。是否允许「距上次成功不足 T 则跳过」？
12. **多站点同一 Chrome profile**：本设计禁止。是否有「同一 Google 账号跨站」的真实需求？
13. **法律与站点条款**：本服务按「自有账号、自托管、人工可接管」设计。具体站点是否允许自动化，由使用方判断。实验文档不把过挑战写成可对外提供的绕过服务。
14. **Camoufox / 云浏览器**：接口留了，但当前证据不支持把它们当默认。何时值得再测？
15. **Kitesurf 类托管浏览器**：挑战域直接 403。是否在驱动层明确拒绝任何带 Worker / Bot Auth 特征的远程浏览器，以免误配？

---

## 17. 分阶段路线

| 阶段 | 内容 | 完成标准 |
|---|---|---|
| P0 本 PR | 设计文档 + 接口骨架 + 假驱动测试 | 文档可评审；`pytest` 通过 |
| P1 驱动与挑战 | PatchrightDriver、Cloudflare handler、Xvfb Docker、对公开 managed challenge 复测 | 在目标部署形态下记录通过率 |
| P2 会话 | profile 落盘、代理绑定、锁、健康检查、`cf_clearance` 复用 | 第二次 fetch 不再点挑战（在有效期内） |
| P3 插件与登录 | 一个真实自有账号站点、CredentialStore、TerminalBroker、TOTP 捷径 | 登录后能抓需登录页 |
| P4 远程人工 | Webhook 或 Telegram、失败截图、可选 noVNC | 服务器上无人值守等待 OTP |
| P5 多 worker | N&gt;1、按会话互斥、按站点限流 | 两会话并行、同会话仍串行 |

每一阶段都保持「主应用不解析挑战、fetch service 不解析业务」。

---

## 18. 骨架与设计的对应关系

骨架实现了：数据模型、错误码、Protocol、FakeDriver、Cloudflare 点击点计算、内存会话/队列/凭据、TerminalBroker 与 FakeBroker、示例插件、编排器的最短成功路径、配置加载、Dockerfile 草图。

骨架未实现：真 Chrome、真挑战点击、FastAPI 进程（`api/app.py` 在未安装 FastAPI 时提供说明性 stub）、真实 vault、真实 Telegram。这些留到评审通过后的 P1–P4。
