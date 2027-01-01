"""本地开发用终端 Broker。输入一次性读取，不写日志。"""

from __future__ import annotations

import asyncio

from stealth_fetch.models import HumanInputRequest, HumanInputResponse, HumanNotice


class TerminalBroker:
    async def request(self, req: HumanInputRequest) -> HumanInputResponse:
        # TODO: 在真正的本地模式里用 asyncio.to_thread(input, ...)，并加超时。
        # 骨架避免阻塞测试进程，直接视为未实现的人工通道。
        _ = req
        await asyncio.sleep(0)
        return HumanInputResponse(request_id=req.request_id, timed_out=True)

    async def notify(self, notice: HumanNotice) -> None:
        # TODO: 打印设备确认提示，不回显任何秘密。
        _ = notice
        await asyncio.sleep(0)
