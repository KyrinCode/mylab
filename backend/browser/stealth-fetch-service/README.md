# stealth-fetch-service

自托管的精简抓取框架：主应用声明要哪一页，服务用可信浏览器身份返回原始结果。

需求见 [docs/requirements.md](docs/requirements.md)。设计见 [docs/design.md](docs/design.md)。

## 问题

1. 主应用与「如何用可信身份拿到页面」能否拆开？
2. 在已有反自动化实测下，单用户、macOS、串行场景需要哪些核心组件？
3. 以后接具体爬虫应用时，能否只加插件和调用方？

## 方法

单 worker 消费有界作业队列。会话写入 SQLite。插件按 `session_id → site_id` 绑定。登录检查失败闭合。Cloudflare 点击后必须复检。人工输入通过 Job 的 `needs_input` 和独立 CLI 完成。HTTP 层是 FastAPI + uvicorn。

## 结论

设计结论（待继续实现，不是上线结论）：

- 抓取身份必须由自托管服务掌握。Kitesurf 过不了 Turnstile。Scrapling 0.5.4 在同一台机器上也没过 managed challenge。
- 只支持 Patchright 自己 launch 的 persistent context。CLI 开调试端口再 CDP attach 会失败。
- `cf_clearance` 出现不等于挑战通过。
- 服务只返回 html / final_url / 状态 / login_state / 尝试统计 / 可选截图；Cookie 留在 profile 里。
- 每个站点账号独占一份 persistent profile。家宽默认直连。

实测记录（2027-01-01，机房 IP，无代理，每项 2 次）：

| 对象 | 结果 |
|---|---|
| Cloudflare Kitesurf | Turnstile 失败；挑战域 403 |
| Patchright headed + 真实 Chrome + 拟人点击 | managed challenge 2/2 |
| Patchright headless / Camoufox / CloakBrowser / SeleniumBase UC/CDP | 0/2 |
| Scrapling 0.5.4 | 两个 managed challenge 均失败 |
| Chrome CLI 调试端口 + CDP attach | 失败，即使驱动换成 Patchright |

2/2 是 Linux headed + Xvfb。Docker 镜像仍需复测。本分支已接上真驱动，但家宽通过率还没有新的实测数据。

## 环境

- Python 3.12；单元测试需要 pytest、httpx、FastAPI
- 真浏览器需要 `pip install -e ".[browser]"`，以及本机 Google Chrome
- 目标运行时：macOS 本机 Chrome；Docker 内 Chrome + Xvfb
- API token 来自环境变量 `STEALTH_FETCH_TOKEN`
- 真浏览器 selftest 需设置 `STEALTH_FETCH_REAL=1`

## 运行

```bash
python3 -m venv .venv
. .venv/bin/activate
pip install -e ".[dev]"
pytest
pip install -e ".[browser]"
export STEALTH_FETCH_TOKEN=dev-token
uvicorn --factory stealth_fetch.api:create_app --host 127.0.0.1 --port 8080
```

默认从 `./sites` 加载插件，并用 Patchright 启动本机 Chrome。`pytest` 默认不跑真浏览器。要跑 selftest：

```bash
STEALTH_FETCH_REAL=1 pytest tests/test_real_selftest.py
# 或
stealth-fetch-cli selftest
```

## 配置

复制 `config.example.yaml` 后按需修改。`load_config(path)` 会解析 YAML；不传路径时使用代码默认值。

```yaml
host: 127.0.0.1
port: 8080
sync_wait_s: 25
data_dir: ./data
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
executable_path: null
credentials_path: null
sites_dir: ./sites
chromium_sandbox: true
extra_sites_dirs: []
```

`host` 必须是 `127.0.0.1`。`headed` 必须为 true。凭据文件若使用，权限必须是 `0600`。`chromium_sandbox` 默认 true，避免 Patchright 自动加上 `--no-sandbox`。部分 Linux / Docker 环境如果无法启用 sandbox，再设为 false。

## 部署

**local（默认）**：macOS 本机 Google Chrome，窗口可见。默认路径已有 Chrome 时用 `channel="chrome"`，不必 `patchright install chrome`。不要最小化窗口。不需要 VNC。

**docker**：容器内 Chrome + Xvfb。需要看屏幕时，由 entrypoint 启动 x11vnc，只绑 `127.0.0.1:5900`，必须设密码。macOS 用屏幕共享：Finder `⌘K`，`vnc://localhost:5900`。远程看屏幕走 SSH 隧道或 Tailscale。Linux 版 Chrome stable 只有 x86_64，Apple Silicon 上的 Docker 需要 amd64 模拟，待实测。若容器里 Chrome sandbox 起不来，把 `chromium_sandbox` 设为 false。

## 用法

启动服务后，请求都带 `Authorization: Bearer $STEALTH_FETCH_TOKEN`。

注册会话：

```bash
curl -s -X POST http://127.0.0.1:8080/v1/sessions \
  -H "Authorization: Bearer $STEALTH_FETCH_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"session_id":"s1","site_id":"sample"}'
```

CLI：

- `stealth-fetch-cli login <session_id>`：拿 profile 锁，headed 打开插件的 `login_url`（没有则 `about:blank`），按 Enter 后关闭。服务占用同一把锁时会拒绝启动。
- `stealth-fetch-cli input`：经 HTTP 轮询 `needs_input`，在终端提问并提交。
- `stealth-fetch-cli selftest`：用临时 profile 和真驱动打开 scrapingcourse 与 nopecha 挑战页，打印通过/失败和尝试统计；任一失败则非零退出。

加一个站点插件：

1. 复制 `sites/_template.py`，填写 `site_id`、`allowed_domains`、`min_interval_s`、`public_paths`。
2. 实现 `passive_logged_in`（返回 `LoginState`）与 `login`。需要人时调用 `ctx.ask_human`。
3. 放到 `sites/`。服务启动时自动加载，跳过 `_` 开头的文件。`site_id` 必须唯一。可选属性 `login_url` 供 CLI `login` 使用。
4. 不想进入 git 历史的真实站点插件，放到 `sites/private/`，或在 `extra_sites_dirs` 里加本地目录。这两个位置同样跳过 `_` 开头的文件。`sites/private/` 已被忽略，不要提交。

爬虫应用：

```python
from stealth_fetch.client import FetchClient

client = FetchClient()
result = client.fetch("https://sample.test/home", "s1")
if result.get("state") == "needs_input":
    # 跑 stealth-fetch-cli input，或自己带 input_request_id 提交
    ...
```

`FetchClient.wait()` 遇到 `needs_input` 会立即返回。解析和存储留在爬虫应用内。

## 状态

`wip`

## 参考

- [Patchright Python](https://github.com/Kaliiiiiiiiii-Vinyzu/patchright-python)
- 实测页面：https://scrapingcourse.com/cloudflare-challenge 、https://nopecha.com/demo/cloudflare
- Scrapling issue #661：https://github.com/D4Vinci/Scrapling/issues/661
