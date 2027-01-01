"""内存假驱动，供单元测试走编排路径。"""

from __future__ import annotations

from stealth_fetch.models import (
    BBox,
    BrowserHandle,
    ClickProfile,
    Cookie,
    FrameInfo,
    LaunchSpec,
    NavigationInfo,
    Point,
)


class FakeDriver:
    name = "fake"

    def __init__(
        self,
        *,
        html: str = "<html><body>ok</body></html>",
        final_url: str | None = None,
        frames: list[FrameInfo] | None = None,
        cookies: list[Cookie] | None = None,
    ) -> None:
        self.html = html
        self.final_url = final_url
        self.frames_data = frames or []
        self.cookies_data = cookies or []
        self.launched: list[LaunchSpec] = []
        self.gotos: list[str] = []
        self.clicks: list[Point] = []
        self.closed = 0
        self.alive = True
        self._current_url = "about:blank"

    async def launch(self, spec: LaunchSpec) -> BrowserHandle:
        if not spec.headed or not spec.no_viewport:
            raise RuntimeError("FakeDriver still enforces headed + no_viewport")
        self.launched.append(spec)
        self.alive = True
        return BrowserHandle(session_id=spec.user_data_dir, driver_name=self.name, raw=spec)

    async def close(self, handle: BrowserHandle) -> None:
        self.closed += 1
        self.alive = False

    async def is_alive(self, handle: BrowserHandle) -> bool:
        _ = handle
        return self.alive

    async def goto(self, handle: BrowserHandle, url: str, timeout_s: float) -> NavigationInfo:
        self.gotos.append(url)
        self._current_url = self.final_url or url
        return NavigationInfo(final_url=self._current_url, status=200)

    async def content(self, handle: BrowserHandle) -> str:
        return self.html

    async def screenshot(self, handle: BrowserHandle, *, clip: BBox | None = None) -> bytes:
        return b"\x89PNG\r\n\x1a\nfake"

    async def cookies(self, handle: BrowserHandle) -> list[Cookie]:
        return list(self.cookies_data)

    async def frames(self, handle: BrowserHandle) -> list[FrameInfo]:
        return list(self.frames_data)

    async def click_humanized(
        self, handle: BrowserHandle, point: Point, *, profile: ClickProfile
    ) -> None:
        self.clicks.append(point)

    async def current_url(self, handle: BrowserHandle) -> str:
        return self._current_url
