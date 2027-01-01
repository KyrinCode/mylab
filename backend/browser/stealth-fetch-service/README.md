# stealth-fetch-service

自托管的精简抓取框架：主应用声明要哪一页，服务用可信浏览器身份返回原始结果。本阶段交付设计和可导入骨架。

完整方案见 [DESIGN.md](DESIGN.md)。讨论用评审意见见 [REVIEW.md](REVIEW.md)，不自动改设计。

## 问题

1. 主应用与「如何用可信身份拿到页面」能否拆开？
2. 在已有反自动化实测下，单用户、macOS、串行场景需要哪些核心组件？
3. 以后接具体爬虫应用时，能否只加插件和调用方？

## 方法

把已拍板的核心收成约 10 个模块：HTTP 作业接口、编排器、常驻浏览器、Cloudflare 处理、按域名路由的插件、本地凭据存储。人工输入只通过 Job 的 `needs_input` 和独立 CLI 完成。

## 结论

设计结论（待继续实现，不是上线结论）：

- 抓取身份必须由自托管服务掌握。Kitesurf 过不了 Turnstile。
- 默认驱动是 Patchright headed + 真实 Chrome。
- 服务只返回 html / final_url / 状态 / 可选截图；Cookie 留在 profile 里。
- 每个站点账号独占一份 persistent profile。家宽默认直连。

实测记录（2027-01-01，机房 IP，无代理，每项 2 次）：

| 对象 | 结果 |
|---|---|
| Cloudflare Kitesurf | Turnstile 失败；挑战域 403 |
| Patchright headed + 真实 Chrome + 拟人点击 | managed challenge 2/2 |
| Patchright headless / Camoufox / CloakBrowser / SeleniumBase UC/CDP | 0/2 |

2/2 是 Linux headed + Xvfb。Docker 镜像仍需复测。

## 如何加一个爬虫

1. 复制 `sites/_template.py`，填写 `site_id`、`allowed_domains`、`min_interval_s`。
2. 实现 `passive_logged_in` 与 `login`；需要人时调用 `ctx.ask_human`。
3. 为该站点账号注册独占 profile 的会话。
4. 爬虫应用使用 `stealth_fetch.client.FetchClient`；人工输入跑 `stealth-fetch-cli`。
5. 解析和存储留在爬虫应用内。

## 环境

- Python 3.12；骨架测试只需 pytest
- 目标运行时：macOS 本机 Chrome；Docker 内 Chrome + Xvfb
- 本阶段不启动真浏览器

## 运行

```bash
python3 -m venv .venv
. .venv/bin/activate
pip install -e ".[dev]"
pytest
```

## 状态

`wip`

## 参考

- [Patchright Python](https://github.com/Kaliiiiiiiiii-Vinyzu/patchright-python)
- 实测页面：https://scrapingcourse.com/cloudflare-challenge 、https://nopecha.com/demo/cloudflare
