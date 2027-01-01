# 设计与骨架评审（讨论稿）

本文只记录问题，不改 `docs/design.md`。按 P0 / P1 / P2 排列。P0 表示按当前骨架实现会出错或卡死；P1 表示动手写 Patchright / HTTP 之前应先定下来；P2 表示可后补。

评审范围：精简后的设计与 stub，站点目录已改为 `sites/`。

---

## P0：不正确，或会直接坏掉

### 1. 全局锁、同步等待、`ask_human` 互相打架

`FetchService.fetch()` 先 `create_task(_run)`，再最多等 `sync_wait_s`。`_run` 里用 `if self._lock.locked()` 判断忙碌，再 `async with self._lock`。登录时 `ask_human` 会在持锁状态下等待最多 `human_input_timeout_s`（默认 180s）。

实际后果：

- 一个 Job 在等人工输入时，全局锁一直被占着。其他 `POST /v1/fetch` 不会排队，而是立刻把新 Job 标成 `SESSION_LOCKED` 失败。
- `locked()` 检查和真正 `acquire` 之间有空隙，两个请求可能都看到锁空闲。
- `sync_wait_s` 默认 25s，人工输入默认 180s。同步调用方几乎总会先拿到 202，然后必须自己轮询；这和「本地串行可以堵住等」的早期说法已经不一致。
- 客户端若在 202 之后断开，后台 Job 仍继续跑，并继续占锁。

建议：

- 用队列或「忙则 409、不创建失败 Job」二选一，并写进 API 合同。
- 不要用 `lock.locked()` 做准入；要么 `acquire` 失败即 409，要么入队。
- 明确：等人工输入期间是否继续占全局锁。若占锁，文档写明「此时所有站点都停」；若不占锁，要另做会话级互斥，避免同一 profile 被第二次登录踩踏。
- `sync_wait_s` 应覆盖「短 fetch」，人工输入一律走 202 + 轮询。

### 2. `FetchClient.wait()` 不处理 `needs_input`

`client.fetch()` 遇到 202 就 `wait()`。`wait()` 只在 `done/failed/expired` 时返回。Job 停在 `needs_input` 时会一直转到 `timeout_s`（默认 300s）再抛错。爬虫应用按 README 调用客户端，登录要 OTP 时会表现为超时，而不是把控制权交给 CLI。

建议：`wait()` 遇到 `needs_input` 立即返回该状态；或提供 `fetch_until_input()`。README 的接入步骤要写上「先处理 needs_input」。

### 3. `passive_logged_in` 返回 `None` 时被当成已登录

编排器只在 `logged_in is False` 时走登录。模板插件在无法判断时返回 `None`。结果是：标记缺失、页面改版、或挑战页被误判时，服务会把未登录页当成功内容返回。设计自己也写了「跳过被动检查会把掉线页当成有效内容」，但骨架的 `None` 路径就是在跳过。

建议：`None` 视为失败或强制登录，不要当成功。至少对声明了需要登录的会话，未知状态应 `LOGIN_REQUIRED`。

### 4. 挑战点击后直接当作已通过

`CloudflareChallenge.resolve()` 在点完 Turnstile 后立刻 `cleared=True`，没有再检测页面，也没有等约 5s。骨架测试只断言点了坐标。真页面上点击失败、挑战刷新、或点到空白处时，后续会把挑战页 HTML 当正文返回。

建议：点击后重新 `detect`；仍在挑战则走软失败 reload + 再试一次。把「已验证的等 5s」补回实现清单。

### 5. 登录失败码可能被归一成 `INTERNAL`

`LoginOutcome.error_code` 若仍使用已删除的码，或插件返回非目标层码，`FetchError` 会 `normalize` 成 `INTERNAL`（HTTP 500）。登录失败应对调用方表现为目标层 `LOGIN_REQUIRED` / 200 + `ok:false`，而不是服务内部错误。

建议：插件只允许返回目标层码；编排器把登录失败固定映射为 `LOGIN_REQUIRED`。

---

## P1：实现前应先修或先定

### 并发与作业

- **等人工输入时其他请求**：见 P0.1。即使接受「全局停摆」，也要让 `GET /v1/jobs/{id}` 和 `POST .../input` 在不抢 fetch 锁的情况下可用。当前 stub 没有 HTTP 实现，这一点还没被测试钉住。
- **Job 表只增不删**：`self.jobs` 无 TTL、无上限。长时间跑会涨内存，截图 bytes 也会挂在 Job 上。建议：完成态保留 N 分钟或最近 M 条；截图落盘后 Job 只留引用。
- **进程重启丢 Job**：内存表、冷却时间戳、常驻浏览器全部丢失。调用方拿着旧 `job_id` 会 400。建议：重启后 Job 查询返回明确的 `expired` 或 404 合同；冷却若要跨重启，需把 `cooldown_until` 写进会话文件。
- **无幂等键**：调用方超时重试会再开一次浏览器作业。建议恢复可选 `idempotency_key`。
- **`create_task` 未保存引用**：极端情况下任务可能被回收。建议把 task 挂在 Job 上。
- **失败截图只打日志**：`screenshot_ref` 写了 `{job_id}.png`，但没有落盘。

### 浏览器与 profile

- **作业中途崩溃**：`is_alive` 只在 acquire/release 时看。`goto` 中途 Chrome 死掉会变成 `INTERNAL`，当前 Job 失败；要等下一次 fetch 才 relaunch。建议：驱动错误映射为可重试的失败，并立刻丢掉坏句柄。
- **卡住检测名不副实**：设计写了 hang detection，骨架只有 `is_alive`。页面死循环不会被发现。建议：给单次 fetch 加硬超时，超时杀浏览器并标 `unhealthy`。
- **Chrome 升级**：常驻进程跨 Chrome 自动更新可能出现协议不匹配。建议：检测到浏览器版本变化就 recycle。
- **SingletonLock**：若 `user_data_dir` 指向用户正在用的系统 Chrome profile，或同一 profile 被第二个 Chrome 打开，启动会失败或损坏 profile。建议：文档和启动检查都禁止使用系统默认 profile；启动前若发现 lock 且进程不是自己，直接失败并提示。
- **专用 profile**：当前设计是每会话一个目录，这是对的。不要为了「像真人」去复用日常浏览 profile。

### 会话状态

- 状态机图里没有「登录失败仍停在 `needs_login`」。代码在失败时不会 `mark_ready`，这一点还对，但下次 fetch 会因为 `session.state is NEEDS_LOGIN` 再次强制登录，即使被动检查已是 True。
- `cooldown` 只在内存。重启后会立刻再撞硬拦截。
- `needs_login` 在被动检查为 `None` 时不会被设置。

建议：画出失败边；冷却和 `needs_login` 若要跨重启，就落盘。

### Cloudflare

- 检测依赖 `"Just a moment"`、`cf-challenge`、frame host。页面文案一变就会漏检。
- 表单内嵌 Turnstile 和整页 interstitial 不是同一种交互：前者页面主体已出来，后者必须先过关。当前一律「发现 frame 就点一次」。
- 软失败路径没有真正等待，也没有验证 reload 后是否还在挑战。
- 硬拦截标记是英文句子，地区页可能是别的文案。
- 挑战 iframe 在 `challenges.cloudflare.com`，但请求路由只看业务 URL。这没问题，只要不要把挑战域写进业务路由。

建议：把 interstitial / widget 分成两种检测；点击或 reload 后必须再 detect；硬拦截同时看 HTTP 403 + 常见 block 页。

### 登录检测

- 假阳性：页面含 `data-logged-in` 字样但实际已过期。
- 假阴性：已登录页没有该标记，模板返回 `None`，按 P0.3 会被当成已登录；若改成未知即失败，又会假阴性变成多余登录。
- 登录成功后用的是**第一次** `nav.final_url` 做检查的代码路径在重登后会更新 `nav`，这一点是对的；但挑战处理后没有重新读取 `current_url`。

建议：被动检查同时看最终 URL 和插件标记；未知状态不要默认成功。

### 插件路由

- `route()` 用会话的 `site_id` 取插件，再检查请求 host 是否落在该插件的 `allowed_domains`。它**不会**在多个插件之间按域名选择。两个站点都声明 `accounts.google.com` 不会冲突，因为路由键是 session，不是 host。这和「按域名路由」的表述不完全一致。
- 裸域 `example.com` 会匹配 `evil.example.com` 这种后缀。对自用或许可接受，但应写明。
- 请求 `https://accounts.google.com/...` 时，只有该会话插件声明了这个域才能过。SSO 跳转发生在浏览器内部，当前不再做导航拦截，所以登录中跳到未声明的第三方域不会被服务发现。
- 没有注册冲突检测：两个插件可以共用同一个 `site_id`，后者覆盖前者。

建议：注册时检查 `site_id` 唯一；写清「路由键是 session.site_id + 请求 host」；SSO 域只用于允许该会话打开登录页，不用于跨插件选择。

### 错误模型

| 情况 | 当前骨架 | 问题 |
|---|---|---|
| 坏 JSON / 缺字段 | `INVALID_REQUEST` 400 | 合理 |
| 未知 session / 域名不匹配 | 也是 400 | 可接受，但和「未找到」混在一起 |
| 全局忙碌 | Job 失败 + `SESSION_LOCKED` 409 | 请求已经创建了失败 Job |
| 冷却中 | `SESSION_COOLDOWN` 409 | 合理，但是服务层；调用方要同时处理 409 和 200+`BLOCKED` |
| 挑战失败 / 硬拦截 / 要登录 / 人工超时 | 目标层 200 + `ok:false` | 合理 |
| 凭据缺失、驱动 stub、未知异常 | `INTERNAL` 500 | 凭据缺失更像配置错误，用 500 会让人去重试 |
| 导航失败 / 超时 | 设计有码，骨架几乎不会产生 | Patchright 实现时要接上 |

`POST /v1/fetch` 在 Job 已失败且错误是服务层时，`job_http_status` 会返回 409/500。同步等待若在 Job 完成前就 202，调用方看到的是 202 而不是最终 409。合同要写清：202 之后以 GET 的最终状态为准。

失败结果不带部分 HTML。对排障不方便，但可接受。

### 安全

- API 绑 `127.0.0.1`，但没有 token。本机任意进程都能 `fetch`、读 HTML、提交 OTP。单用户机器上或许可接受，仍建议加本地 token。
- `POST /v1/jobs/{id}/input` 无认证、无一次性 nonce。知道 `job_id` 就能抢答或提交错误 OTP。
- 凭据 JSON 按普通文件读取，不检查权限。建议拒绝 group/other 可读的文件。
- 返回的 HTML 可能含邮箱、token、订单。日志不要打 HTML 正文。
- VNC 密码只在 entrypoint 注释里。实现时必须生成或注入，不能空密码。
- CLI 骨架直接调内存 `FetchService`，接 HTTP 后要改走客户端，否则会变成第二套控制面。

### 内容提取

- `content()` 若在 JS 渲染完成前调用，会拿到空壳。请求里已去掉 `wait_for` / selector。
- 下载、PDF、图片等非 HTML 没有分支。
- 大页面一次性进内存。
- Patchright/`page.goto` 的 status 可能为空（例如同页跳转）。`target_status` 不能当成总是有值。
- 没有响应头。爬虫若要 `Content-Type` 或重定向链，现在拿不到。

建议：至少恢复可选 `wait_for=selector`；非 HTML 返回明确错误；文档写明 status 可空。

### 限速

`min_interval_s` 在持有全局锁时 `sleep`。一个慢站点会拖住所有站点。单用户串行下或许可接受，但应写明是「全局串行 + 站点间隔」，不是独立的站点限速器。

### Docker / Apple Silicon

镜像装的是 amd64 Chrome。Apple Silicon 上要靠模拟。Xvfb + 模拟 + headed Chrome 的挑战通过率还没有数据。这仍是开放实测项，不是文档笔误。

### 测试

现有 9 个测试覆盖假驱动主路径，但没有覆盖：锁竞争、`needs_input` 期间第二请求、客户端 `wait()`、`passive_logged_in is None`、点击后仍在挑战、Job 清理。这些正好对应上面的 P0。

### 爬虫应用还缺什么

对「只拿一页 HTML」够用。真要写爬虫，通常还要：

- 可选等待选择器或网络空闲
- 页内点击 / 翻页，而不只是 `fetch(url)`
- 明确的下载处理
- 会话注册 API（现在连 `POST /v1/sessions` 都从精简 API 里拿掉了）
- 客户端对 `needs_input` 的处理

没有会话注册接口的话，爬虫无法只靠 HTTP 接入，还得改服务内存。这是接入层缺口。

---

## P2：可后补

- 设计仍写 CLI「发现 needs_input」，但 HTTP 没有 list jobs；CLI 的 `main()` 也不轮询服务。
- `human_input_timeout_s` 配在服务上，但 `ask_human` 用的是插件传入的 timeout。
- Dockerfile 仍写着 noVNC 端口注释，和「VNC 只在部署层」不完全一致。
- 配置加载不解析 YAML，示例文件只被检查存在。
- 截图默认关闭，失败截图又不落盘，排障材料不够。
- 没有结构化的「当前锁被哪个 job 持有」便于 CLI 显示。
- 多账户同站：两个 session 可以指向同一 `site_id`、不同 profile，这是合理的；文档没写。

---

## 建议的处理顺序

1. 先定锁与 `needs_input` 期间的并发合同，并修客户端 `wait()`。
2. 把 `None` 登录状态和「点击即通过」改成失败闭合。
3. 补会话注册、幂等、Job 清理、失败截图落盘。
4. 再实现 Patchright、等待条件、Cloudflare 复检。
5. Docker / Apple Silicon 单独实测，不和功能开发混在一次结论里。

---

## Resolution

所有者已批准按下列方式处理。未列入批准范围的项标为仍开放。

| 发现 | 处理 |
|---|---|
| P0.1 全局锁与 `ask_human` | 改为有界队列 + 单 worker。API 只入队。队列满 503。`needs_input` 继续占用 worker，文档写明。 |
| P0.2 `FetchClient.wait()` | 遇到 `needs_input` 立即返回。 |
| P0.3 `passive_logged_in is None` | 改为 `LoginState`。`UNKNOWN` 视为未登录，除非 URL 在 `public_paths`。模板抛 `NotImplementedError`。 |
| P0.4 点击即通过 | 改为 detect → click → wait → re-detect。 |
| P0.5 登录失败变 500 | 登录失败和缺凭据固定为 `LOGIN_REQUIRED`。 |
| 等人工输入时其他请求 | 其他 fetch 入队；`GET` / `input` 不经过 worker。 |
| Job 表只增不删 | 已结束 Job 按 `job_ttl_s` 清理。 |
| 重启丢 Job | 接受。冷却和会话状态写入 SQLite。 |
| 无幂等键 | 仍开放。 |
| `create_task` 未保存 | worker 任务挂在 `FetchService` 上。 |
| 失败截图不落盘 | 仍开放。骨架仍只在内存里截图。 |
| 作业中途崩溃 | 映射为崩溃，relaunch 后自动重试一次，再失败为 `BROWSER_CRASHED`。 |
| 卡住检测 | 增加 `fetch_timeout_s` 看门狗。 |
| Chrome 升级 | 仍开放。 |
| SingletonLock / 系统 profile | 拒绝系统默认目录；profile 必须在 `profile_root` 下；目录文件锁。 |
| 专用 profile | 保持每会话一份。 |
| 登录失败状态边 | 状态机补上 `needs_login → needs_login`。 |
| cooldown 只在内存 | 写入 SQLite。 |
| Cloudflare 文案检测 | 改为结构信号；区分 widget / interstitial；不把 `cf_clearance` 当成功。 |
| 路由表述 | 改为 `session_id → site_id`；域名只校验 URL 归属。 |
| 重复 `site_id` | 注册时拒绝。 |
| 错误表 | 按新合同更新；补 `PLUGIN_ERROR` / `BROWSER_CRASHED` / `UNSUPPORTED_CONTENT`。 |
| 无 token / input 可抢答 | 绑 127.0.0.1 + bearer token；input 必须带 `input_request_id`。 |
| 凭据文件权限 | 非 0600 拒绝。 |
| CLI 不走 HTTP | `input` 经 `FetchClient` 轮询。 |
| 缺少 `wait_for` / 非 HTML | 恢复可选 `wait_for`；非 HTML 与超大正文报错。 |
| 限速在锁里 sleep | worker 按 `next_allowed_at` 挑选就绪 Job。 |
| Docker / Apple Silicon | 仍开放，需实测。 |
| 测试缺口 | 补了排队、`needs_input`、未知登录态、点击后复检等合同测试。 |
| 会话注册 API | 增加 `POST/GET /v1/sessions`。 |
| 页内点击 / 翻页 | 仍开放，超出本轮 fetch 合同。 |
| CLI 无 list jobs | 增加 `GET /v1/jobs` 供 CLI 发现 `needs_input`。 |
| 插件 timeout 覆盖服务默认 | `ask_human` 默认用 `human_input_timeout_s`。 |
| Dockerfile noVNC 注释 | 已删。 |
| 配置不解析 YAML | `load_config` 解析 YAML。 |
| 家宽 IP 变更、站点 ToS | 仍开放。 |
