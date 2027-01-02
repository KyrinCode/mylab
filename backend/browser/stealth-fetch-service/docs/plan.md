# 实现计划（中间文档）

本文只存在于未合并分支。合并到 `main` 前必须删除；仍有效的结论先写入 `README.md`、`docs/requirements.md` 或 `docs/design.md`。

## 完成标准

实验可以标为 `done` 的条件：下面第 1–5 步都完成，实测数据写入 README「结论」，根目录实验索引已更新，且 `docs/plan.md` 已删除。

完成范围不包括：幂等键、失败截图落盘、Chrome 升级后 recycle、页内交互。

## 顺序

### 1. 真驱动与接入（本 PR 主工作）

- [x] `PatchrightDriver`：只 `launch_persistent_context`，headed，`no_viewport=True`，不改 UA，不加额外 stealth 参数
- [x] 已验证的 Turnstile 找框与拟人点击，接入 detect → click → wait → re-detect
- [x] 从 `sites/` 自动加载插件，跳过 `_` 开头文件，`site_id` 必须唯一
- [x] CLI `login <session_id>`：拿 profile 锁，headed 打开登录页，等用户按 Enter
- [x] CLI `selftest`：用真驱动跑 scrapingcourse 与 nopecha 挑战页，失败则非零退出

完成标准：`pip install -e ".[dev]" && pytest` 通过；FakeDriver 单测仍过；autoload 与点击复检有单测；真浏览器 selftest 为可选，需 `STEALTH_FETCH_REAL=1`。

实测记录：所有者测试机（Patchright 基线曾 2/2 通过的同一台 Linux、Xvfb headed、机房 IP）上，`stealth-fetch-cli selftest` 跑 4 次：scrapingcourse 4/4 通过（attempts=1）；nopecha 3/4 通过。唯一一次失败是导航竞态，不是检测失败：`outcome=Page.query_selector_all: Execution context was destroyed, most likely because of a navigation.` 挑战已通过并开始跳转时，找框 / 复检仍在查 DOM。云端 VM 上的同一次 selftest 失败，说明环境会影响结果。

### 2. 所有者 Mac 上的 local 实测

家宽住宅 IP。验证：已验证配置下的 CF 通过率；服务重启后 session / `cf_clearance` 仍可用；人工输入端到端；杀掉 Chrome 后的崩溃恢复。

实测记录（所有者 Mac，日常网络）：

- [x] `stealth-fetch-cli selftest`：scrapingcourse 与 nopecha 两个挑战页均为 4/4。
- [x] 经服务访问时，同一 session 内复用了 `cf_clearance`。
- [x] 服务重启后，会话从 SQLite 重新加载；两个挑战页都返回 200，没有再出现挑战。
- [x] 人工输入：`needs_input` 后，另一个请求排队并返回 202；错误 `input_request_id` 返回 409；正确提交返回 200；作业成功且 `relogged=true`；重复提交返回 409；无 token 返回 401。
- [x] 崩溃恢复：`kill -9` Chrome 后，下一次 fetch 重新拉起浏览器并成功，没有再出现挑战。

### 3. 一个真实站点插件

端到端：登录、掉线检测、验证码交给人。站点由所有者选定。

### 4. Docker 模式

尤其是 Apple Silicon 上 amd64 Chrome 模拟、挑战通过、VNC 查看。若不可行，文档写明 Docker 仅支持 x86。

### 5. 收尾

实测数据写入 README「结论」，状态改为 `done`，更新根 README 索引，删除 `docs/plan.md`。
