"""测试用 Broker：按队列返回预设输入。"""

from __future__ import annotations

from collections import deque

from stealth_fetch.models import HumanInputRequest, HumanInputResponse, HumanNotice


class FakeBroker:
    def __init__(self, replies: list[str] | None = None) -> None:
        self.replies = deque(replies or [])
        self.requests: list[HumanInputRequest] = []
        self.notices: list[HumanNotice] = []

    async def request(self, req: HumanInputRequest) -> HumanInputResponse:
        self.requests.append(req)
        if not self.replies:
            return HumanInputResponse(request_id=req.request_id, timed_out=True)
        value = self.replies.popleft()
        if req.kind == "choice":
            return HumanInputResponse(request_id=req.request_id, choice_id=value, confirmed=True)
        if req.kind == "confirm":
            return HumanInputResponse(request_id=req.request_id, confirmed=value.lower() in {"y", "yes", "ok", "1"})
        return HumanInputResponse(request_id=req.request_id, value=value, confirmed=True)

    async def notify(self, notice: HumanNotice) -> None:
        self.notices.append(notice)
