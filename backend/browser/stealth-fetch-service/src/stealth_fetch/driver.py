"""浏览器驱动。只支持 Patchright 自己 launch 的 persistent context，不支持 CDP attach。"""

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
    PageHandle,
    Point,
)


class BrowserCrash(Exception):
    """浏览器进程已死或页面失联。"""


class BrowserDriver(Protocol):
    name: str

    async def launch(self, spec: LaunchSpec) -> BrowserHandle: ...
    async def close(self, handle: BrowserHandle) -> None: ...
    async def is_alive(self, handle: BrowserHandle) -> bool: ...
    async def new_page(self, handle: BrowserHandle) -> PageHandle: ...
    async def close_page(self, page: PageHandle) -> None: ...
    async def goto(self, page: PageHandle, url: str, timeout_s: float) -> NavigationInfo: ...
    async def reload(self, page: PageHandle, timeout_s: float) -> NavigationInfo: ...
    async def wait_for_selector(self, page: PageHandle, selector: str, timeout_s: float) -> None: ...
    async def content(self, page: PageHandle) -> str: ...
    async def screenshot(self, page: PageHandle, *, clip: BBox | None = None) -> bytes: ...
    async def frames(self, page: PageHandle) -> list[FrameInfo]: ...
    async def click_humanized(self, page: PageHandle, point: Point, *, profile: ClickProfile) -> None: ...
    async def current_url(self, page: PageHandle) -> str: ...
    async def cookies(self, handle: BrowserHandle) -> list[dict[str, str]]: ...


class FakeDriver:
    name = "fake"

    def __init__(
        self,
        *,
        html: str = "<html><body data-logged-in>ok</body></html>",
        final_url: str | None = None,
        frames: list[FrameInfo] | None = None,
        status: int = 200,
        headers: dict[str, str] | None = None,
        content_type: str = "text/html",
        challenge_clears_on_click: bool = True,
    ) -> None:
        self.html = html
        self.final_url = final_url
        self.frames_data = frames or []
        self.status = status
        self.headers = headers or {}
        self.content_type = content_type
        self.challenge_clears_on_click = challenge_clears_on_click
        self.launched: list[LaunchSpec] = []
        self.gotos: list[str] = []
        self.reloads = 0
        self.clicks: list[Point] = []
        self.closed = 0
        self.pages_opened = 0
        self.pages_closed = 0
        self.alive = True
        self.crash_next = False
        self._current_url = "about:blank"
        self._cookie_jar: list[dict[str, str]] = []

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

    async def new_page(self, handle: BrowserHandle) -> PageHandle:
        self._ensure_alive()
        self.pages_opened += 1
        return PageHandle(page_id=f"p{self.pages_opened}")

    async def close_page(self, page: PageHandle) -> None:
        self.pages_closed += 1

    async def goto(self, page: PageHandle, url: str, timeout_s: float) -> NavigationInfo:
        self._ensure_alive()
        if self.crash_next:
            self.crash_next = False
            self.alive = False
            raise BrowserCrash("chrome died")
        self.gotos.append(url)
        self._current_url = self.final_url or url
        return NavigationInfo(
            final_url=self._current_url,
            status=self.status,
            headers=dict(self.headers),
            content_type=self.content_type,
        )

    async def reload(self, page: PageHandle, timeout_s: float) -> NavigationInfo:
        self._ensure_alive()
        self.reloads += 1
        return NavigationInfo(
            final_url=self._current_url,
            status=self.status,
            headers=dict(self.headers),
            content_type=self.content_type,
        )

    async def wait_for_selector(self, page: PageHandle, selector: str, timeout_s: float) -> None:
        if selector not in self.html:
            raise FetchError(ErrorCode.TIMEOUT, f"selector not found: {selector}")

    async def content(self, page: PageHandle) -> str:
        self._ensure_alive()
        return self.html

    async def screenshot(self, page: PageHandle, *, clip: BBox | None = None) -> bytes:
        return b"\x89PNG\r\n\x1a\nfake"

    async def frames(self, page: PageHandle) -> list[FrameInfo]:
        return list(self.frames_data)

    async def click_humanized(self, page: PageHandle, point: Point, *, profile: ClickProfile) -> None:
        self.clicks.append(point)
        if self.challenge_clears_on_click:
            self.frames_data = []
            self.headers.pop("cf-mitigated", None)
            if "Just a moment" in self.html or "_cf_chl_opt" in self.html:
                self.html = "<html><body data-logged-in>cleared</body></html>"

    async def current_url(self, page: PageHandle) -> str:
        return self._current_url

    async def cookies(self, handle: BrowserHandle) -> list[dict[str, str]]:
        return list(self._cookie_jar)

    def _ensure_alive(self) -> None:
        if not self.alive:
            raise BrowserCrash("chrome is not alive")


class PatchrightDriver:
    """只通过 launch_persistent_context 启动。禁止 CLI 开调试端口后再 CDP attach。"""

    name = "patchright"

    async def launch(self, spec: LaunchSpec) -> BrowserHandle:
        raise FetchError(ErrorCode.INTERNAL, "PatchrightDriver is a stub")

    async def close(self, handle: BrowserHandle) -> None:
        raise FetchError(ErrorCode.INTERNAL, "PatchrightDriver is a stub")

    async def is_alive(self, handle: BrowserHandle) -> bool:
        return False

    async def new_page(self, handle: BrowserHandle) -> PageHandle:
        raise FetchError(ErrorCode.INTERNAL, "PatchrightDriver is a stub")

    async def close_page(self, page: PageHandle) -> None:
        raise FetchError(ErrorCode.INTERNAL, "PatchrightDriver is a stub")

    async def goto(self, page: PageHandle, url: str, timeout_s: float) -> NavigationInfo:
        raise FetchError(ErrorCode.INTERNAL, "PatchrightDriver is a stub")

    async def reload(self, page: PageHandle, timeout_s: float) -> NavigationInfo:
        raise FetchError(ErrorCode.INTERNAL, "PatchrightDriver is a stub")

    async def wait_for_selector(self, page: PageHandle, selector: str, timeout_s: float) -> None:
        raise FetchError(ErrorCode.INTERNAL, "PatchrightDriver is a stub")

    async def content(self, page: PageHandle) -> str:
        raise FetchError(ErrorCode.INTERNAL, "PatchrightDriver is a stub")

    async def screenshot(self, page: PageHandle, *, clip: BBox | None = None) -> bytes:
        raise FetchError(ErrorCode.INTERNAL, "PatchrightDriver is a stub")

    async def frames(self, page: PageHandle) -> list[FrameInfo]:
        raise FetchError(ErrorCode.INTERNAL, "PatchrightDriver is a stub")

    async def click_humanized(self, page: PageHandle, point: Point, *, profile: ClickProfile) -> None:
        raise FetchError(ErrorCode.INTERNAL, "PatchrightDriver is a stub")

    async def current_url(self, page: PageHandle) -> str:
        raise FetchError(ErrorCode.INTERNAL, "PatchrightDriver is a stub")

    async def cookies(self, handle: BrowserHandle) -> list[dict[str, str]]:
        raise FetchError(ErrorCode.INTERNAL, "PatchrightDriver is a stub")
