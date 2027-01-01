# stealth-fetch-service

自托管的精简抓取框架：主应用声明要哪一页，服务用可信浏览器身份返回原始结果。本阶段交付设计和可导入骨架。

完整方案见 [docs/design.md](docs/design.md)。评审过程稿见 [docs/review.md](docs/review.md)，合并前会删掉。

## 问题

1. 主应用与「如何用可信身份拿到页面」能否拆开？
2. 在已有反自动化实测下，单用户、macOS、串行场景需要哪些核心组件？
3. 以后接具体爬虫应用时，能否只加插件和调用方？

## 方法

单 worker 消费有界作业队列。会话写入 SQLite。插件按 `session_id → site_id` 绑定，域名只做归属校验。登录检查失败闭合。Cloudflare 点击后必须复检。人工输入通过 Job 的 `needs_input` 和独立 CLI 完成。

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

2/2 是 Linux headed + Xvfb。Docker 镜像仍需复测。

## 如何加一个爬虫

1. 复制 `sites/_template.py`，填写 `site_id`、`allowed_domains`、`min_interval_s`、`public_paths`。
2. 实现 `passive_logged_in`（返回 `LoginState`）与 `login`；需要人时调用 `ctx.ask_human`。
3. `POST /v1/sessions` 注册会话。
4. 爬虫应用使用 `stealth_fetch.client.FetchClient`。若返回 `needs_input`，跑 `stealth-fetch-cli input`。
5. 解析和存储留在爬虫应用内。

## 环境

- Python 3.12；骨架测试需要 pytest、httpx、FastAPI
- 目标运行时：macOS 本机 Chrome；Docker 内 Chrome + Xvfb
- 本阶段不启动真浏览器
- API token 来自环境变量 `STEALTH_FETCH_TOKEN`

## 运行

```bash
python3 -m venv .venv
. .venv/bin/activate
pip install -e ".[dev]"
pytest
export STEALTH_FETCH_TOKEN=dev-token
uvicorn --factory stealth_fetch.api:create_app --host 127.0.0.1 --port 8080
```

## 状态

`wip`

## 参考

- [Patchright Python](https://github.com/Kaliiiiiiiiii-Vinyzu/patchright-python)
- 实测页面：https://scrapingcourse.com/cloudflare-challenge 、https://nopecha.com/demo/cloudflare
- Scrapling issue #661：https://github.com/D4Vinci/Scrapling/issues/661
