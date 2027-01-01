# stealth-fetch-service

设计一套自托管的 stealth fetch service：主应用只声明要抓什么，服务用可信浏览器身份把原始页面拿回来。本阶段交付详细设计和可导入的接口骨架，供评审讨论。

完整方案见 [DESIGN.md](DESIGN.md)。

## 问题

1. 主应用与「如何用可信身份拿到页面」能否拆成两个边界清晰的组件？
2. 在已有反自动化实测的前提下，服务内部应如何划分驱动、挑战处理、会话、站点插件和人工输入？
3. 会话、代理、profile、凭据和人工接管应如何绑定，才能复用 `cf_clearance` 并在掉线后重新登录？

## 方法

先把 2027-01-01 的机房 IP 实测写成动机，再按单一职责、依赖倒置和可插拔原则写出组件边界、Protocol、数据模型和状态机。代码只做到：包可导入、假驱动能跑通最短 fetch、Cloudflare 点击点可单测、示例插件通过 Broker 要 OTP。真 Chrome 与公开挑战页复测留给后续阶段。

## 结论

设计结论（待评审，不是上线结论）：

- 抓取身份必须由自托管服务掌握。Cloudflare Kitesurf 这类 Workers agent browser 过不了 Turnstile：`challenges.cloudflare.com` 对挑战脚本返回 403，请求带 `CF-Worker` 与 Web Bot Auth 签名头。
- 默认驱动应是 Patchright headed + 真实 Chrome，而不是 headless 或当前测过的其他栈。
- fetch service 默认只返回 HTML / 截图；Cookie 留在服务边界内，业务解析留在主应用。
- 一个站点账号 / 一个会话独占一份 persistent profile 和一条固定出口。家宽默认直连；凭据只通过 ref 在登录时读取。
- 运行模式可在 macOS `local`（本机 Chrome，窗口可见，不用 VNC）和 `docker`（Chrome + Xvfb）之间切换。
- 浏览器在服务进程存活期间常驻；插件按域名路由并限制允许域；docker 模式按需开 VNC，noVNC 可选。

实测记录（2027-01-01，机房 IP，无代理，每项 2 次）：

| 对象 | 结果 |
|---|---|
| Cloudflare Kitesurf | Turnstile 失败；挑战域 403 |
| Patchright headed + `channel="chrome"` + persistent context + `no_viewport=True` + 无自定义 UA/args + Turnstile 拟人点击 | managed challenge 2/2 |
| Patchright headless | 0/2 |
| Camoufox | 0/2 |
| CloakBrowser（闭源二进制） | 0/2 |
| SeleniumBase UC/CDP | 0/2 |

补充：

- 测试页：`scrapingcourse.com/cloudflare-challenge`、`nopecha.com/demo/cloudflare`。
- `nopecha` / `2captcha` 的 Turnstile demo 使用测试 sitekey `3x00000000000000000000FF`，只能验证点击逻辑。
- 已验证点击：等待约 5s；`page.frames` 找 `challenges.cloudflare.com`，`frame_element().bounding_box()`，跳过边长 &lt; 20px；距左边 30px、垂直居中点击；二次 Bézier 18–28 步，步间 8–25ms，按下 60–120ms。
- 上述 2/2 是在 Linux 机器上 headed + Xvfb 测得的，不是物理显示器。Docker 镜像仍需单独复测。

已拍板的设计决策和仍待验证的风险见 DESIGN.md 第 16 节。

## 环境

- Python 3.12（骨架仅用标准库；开发测试需要 pytest）
- 设计目标运行时：macOS 本机 Google Chrome stable（`local`），以及 Docker 内 Chrome + Xvfb（`docker`）
- 本阶段不安装 Chrome，也不启动浏览器
- 上游参考：Patchright Python README 的 headed persistent Chrome 配置

## 运行

在本目录执行：

```bash
python3 -m venv .venv
. .venv/bin/activate
pip install -e ".[dev]"
pytest
```

可选：若要查看 FastAPI stub 在安装 Web 依赖后的形态：

```bash
pip install -e ".[api]"
python -c "from stealth_fetch.api.app import create_app; print(create_app())"
```

Dockerfile 与 `deploy/entrypoint.sh` 是部署草图，本阶段不要求把镜像跑起来。

## 状态

`wip`

## 参考

- [Patchright Python](https://github.com/Kaliiiiiiiiii-Vinyzu/patchright-python)
- [Patchright Node](https://github.com/Kaliiiiiiiiii-Vinyzu/patchright-nodejs)
- [Playwright Python](https://playwright.dev/python/)
- Cloudflare Turnstile 测试 sitekey 说明：demo 页 `3x00000000000000000000FF`
- 实测页面：https://scrapingcourse.com/cloudflare-challenge 、https://nopecha.com/demo/cloudflare
