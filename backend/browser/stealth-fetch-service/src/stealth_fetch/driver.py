"""浏览器驱动。Protocol 只为测试替换 FakeDriver；生产实现是 Patchright。"""

from __future__ import annotations

from typing import Protocol

from stealth_fetch.errors import ErrorCode, FetchError
from stealth_fetch.models import (
    BBox,
    BrowserHandle,
    ClickProfile,
    FrameInfo,
    LaunchSpec,
    NavigationInfo,
    Point,
)


class BrowserDriver(Protocol):
    name: str

    async def launch(self, spec: LaunchSpec) -> BrowserHandle: ...
    async def close(self, handle: BrowserHandle) -> None: ...
    async def is_alive(self, handle: BrowserHandle) -> bool: ...
    async def goto(self, handle: BrowserHandle, url: str, timeout_s: float) -> NavigationInfo: ...
    async def reload(self, handle: BrowserHandle, timeout_s: float) -> NavigationInfo: ...
    async def content(self, handle: BrowserHandle) -> str: ...
    async def screenshot(self, handle: BrowserHandle, *, clip: BBox | None = None) -> bytes: ...
    async def frames(self, handle: BrowserHandle) -> list[FrameInfo]: ...
    async def click_humanized(
        self, handle: BrowserHandle, point: Point, *, profile: ClickProfile
    ) -> None: ...
    async def current_url(self, handle: BrowserHandle) -> str: ...


class FakeDriver:
    name = "fake"

    def __init__(
        self,
        *,
        html: str = "<html><body>ok</body></html>",
        final_url: str | None = None,
        frames: list[FrameInfo] | None = None,
    ) -> None:
        self.html = html
        self.final_url = final_url
        self.frames_data = frames or []
        self.launched: list[LaunchSpec] = []
        self.gotos: list[str] = []
        self.reloads = 0
        self.clicks: list[Point] = []
        self.closed = 0
        self.alive = True
        self._current_url = "about:blank"

    async def launch(self, spec: LaunchSpec) -> BrowserHandle:
        if not spec.headed or not spec.no_viewport:
            raise RuntimeError("headed + no_viewport required")
        self.launched.append(spec)
        self.alive = True
        return BrowserHandle(session_id=spec.user_data_dir, driver_name=self.name, raw=spec)

    async def close(self, handle: BrowserHandle) -> None:
        self.closed += 1
        self.alive = False

    async def is_alive(self, handle: BrowserHandle) -> bool:
        return self.alive

    async def goto(self, handle: BrowserHandle, url: str, timeout_s: float) -> NavigationInfo:
        self.gotos.append(url)
        self._current_url = self.final_url or url
        return NavigationInfo(final_url=self._current_url, status=200)

    async def reload(self, handle: BrowserHandle, timeout_s: float) -> NavigationInfo:
        self.reloads += 1
        return NavigationInfo(final_url=self._current_url, status=200)

    async def content(self, handle: BrowserHandle) -> str:
        return self.html

    async def screenshot(self, handle: BrowserHandle, *, clip: BBox | None = None) -> bytes:
        return b"\x89PNG\r\n\x1a\nfake"

    async def frames(self, handle: BrowserHandle) -> list[FrameInfo]:
        return list(self.frames_data)

    async def click_humanized(
        self, handle: BrowserHandle, point: Point, *, profile: ClickProfile
    ) -> None:
        self.clicks.append(point)

    async def current_url(self, handle: BrowserHandle) -> str:
        return self._current_url


class PatchrightDriver:
    """Patchright 启动合同：persistent context、channel=chrome、headed、no_viewport、不改 UA。"""

    name = "patchright"

    async def launch(self, spec: LaunchSpec) -> BrowserHandle:
        raise FetchError(ErrorCode.INTERNAL, "PatchrightDriver is a stub")

    async def close(self, handle: BrowserHandle) -> None:
        raise FetchError(ErrorCode.INTERNAL, "PatchrightDriver is a stub")

    async def is_alive(self, handle: BrowserHandle) -> bool:
        return False

    async def goto(self, handle: BrowserHandle, url: str, timeout_s: float) -> NavigationInfo:
        raise FetchError(ErrorCode.INTERNAL, "PatchrightDriver is a stub")

    async def reload(self, handle: BrowserHandle, timeout_s: float) -> NavigationInfo:
        raise FetchError(ErrorCode.INTERNAL, "PatchrightDriver is a stub")

    async def content(self, handle: BrowserHandle) -> str:
        raise FetchError(ErrorCode.INTERNAL, "PatchrightDriver is a stub")

    async def screenshot(self, handle: BrowserHandle, *, clip: BBox | None = None) -> bytes:
        raise FetchError(ErrorCode.INTERNAL, "PatchrightDriver is a stub")

    async def frames(self, handle: BrowserHandle) -> list[FrameInfo]:
        raise FetchError(ErrorCode.INTERNAL, "PatchrightDriver is a stub")

    async def click_humanized(
        self, handle: BrowserHandle, point: Point, *, profile: ClickProfile
    ) -> None:
        raise FetchError(ErrorCode.INTERNAL, "PatchrightDriver is a stub")

    async def current_url(self, handle: BrowserHandle) -> str:
        raise FetchError(ErrorCode.INTERNAL, "PatchrightDriver is a stub")
