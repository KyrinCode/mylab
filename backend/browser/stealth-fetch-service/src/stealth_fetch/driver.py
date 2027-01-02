"""浏览器驱动。只支持 Patchright 自己 launch 的 persistent context，不支持 CDP attach。"""

from __future__ import annotations

from typing import Any, Protocol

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


class NavigationRace(Exception):
    """页面正在跳转，当前 DOM 查询失效。"""


_NAVIGATION_MARKERS = (
    "execution context was destroyed",
    "most likely because of a navigation",
    "frame was detached",
    "frame detached",
    "target closed",
    "navigating and changing the content",
)


def is_navigation_race(exc: BaseException) -> bool:
    message = str(exc).lower()
    return any(marker in message for marker in _NAVIGATION_MARKERS)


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
    async def wait_ready(self, page: PageHandle, timeout_s: float = 15.0) -> None: ...
    async def latest_navigation(self, page: PageHandle) -> NavigationInfo | None: ...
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
        self._latest_nav: NavigationInfo | None = None
        self.latest_nav_available = True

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
        nav = NavigationInfo(
            final_url=self._current_url,
            status=self.status,
            headers=dict(self.headers),
            content_type=self.content_type,
        )
        self._latest_nav = nav
        return nav

    async def reload(self, page: PageHandle, timeout_s: float) -> NavigationInfo:
        self._ensure_alive()
        self.reloads += 1
        nav = NavigationInfo(
            final_url=self._current_url,
            status=self.status,
            headers=dict(self.headers),
            content_type=self.content_type,
        )
        self._latest_nav = nav
        return nav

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
            if self.status in {403, 503}:
                self.status = 200
            self._latest_nav = NavigationInfo(
                final_url=self._current_url,
                status=self.status,
                headers=dict(self.headers),
                content_type=self.content_type,
            )

    async def current_url(self, page: PageHandle) -> str:
        return self._current_url

    async def wait_ready(self, page: PageHandle, timeout_s: float = 15.0) -> None:
        return None

    async def latest_navigation(self, page: PageHandle) -> NavigationInfo | None:
        if not self.latest_nav_available:
            return None
        return self._latest_nav

    async def cookies(self, handle: BrowserHandle) -> list[dict[str, str]]:
        return list(self._cookie_jar)

    def _ensure_alive(self) -> None:
        if not self.alive:
            raise BrowserCrash("chrome is not alive")


async def human_move_click(mouse: Any, x: float, y: float, state: dict[str, Any], profile: ClickProfile) -> None:
    import asyncio
    import random

    sx, sy = state.get("pos", (random.randint(200, 600), random.randint(200, 500)))
    steps = random.randint(profile.bezier_steps_min, profile.bezier_steps_max)
    jitter = profile.control_jitter_px
    cx = (sx + x) / 2 + random.uniform(-jitter, jitter)
    cy = (sy + y) / 2 + random.uniform(-jitter, jitter)
    for i in range(1, steps + 1):
        t = i / steps
        px = (1 - t) ** 2 * sx + 2 * (1 - t) * t * cx + t ** 2 * x
        py = (1 - t) ** 2 * sy + 2 * (1 - t) * t * cy + t ** 2 * y
        await mouse.move(px, py)
        await asyncio.sleep(random.uniform(profile.step_jitter_ms_min, profile.step_jitter_ms_max) / 1000)
    await asyncio.sleep(random.uniform(profile.pre_press_ms_min, profile.pre_press_ms_max) / 1000)
    await mouse.down()
    await asyncio.sleep(random.uniform(profile.press_ms_min, profile.press_ms_max) / 1000)
    await mouse.up()
    state["pos"] = (x, y)


class PatchrightDriver:
    """只通过 launch_persistent_context 启动。禁止 CLI 开调试端口后再 CDP attach。"""

    name = "patchright"

    def __init__(self) -> None:
        self._playwright: Any = None

    async def launch(self, spec: LaunchSpec) -> BrowserHandle:
        if not spec.headed or not spec.no_viewport:
            raise FetchError(ErrorCode.INVALID_REQUEST, "headed + no_viewport required")
        try:
            from patchright.async_api import async_playwright
        except ImportError as exc:
            raise FetchError(ErrorCode.INTERNAL, "patchright is not installed") from exc
        if self._playwright is None:
            self._playwright = await async_playwright().start()
        kwargs: dict[str, Any] = {
            "channel": spec.channel or "chrome",
            "headless": not spec.headed,
            "no_viewport": True,
            "chromium_sandbox": spec.chromium_sandbox,
        }
        if spec.executable_path:
            kwargs["executable_path"] = spec.executable_path
        if spec.proxy:
            kwargs["proxy"] = {"server": spec.proxy}
        context = await self._playwright.chromium.launch_persistent_context(spec.user_data_dir, **kwargs)
        runtime = {"context": context, "alive": True, "mouse": {}}
        handle = BrowserHandle(session_id=spec.user_data_dir, driver_name=self.name, raw=runtime)

        def _dead(*_args: object) -> None:
            runtime["alive"] = False

        context.on("close", _dead)
        browser = context.browser
        if browser is not None:
            browser.on("disconnected", _dead)
        return handle

    async def close(self, handle: BrowserHandle) -> None:
        runtime = handle.raw or {}
        context = runtime.get("context")
        runtime["alive"] = False
        if context is not None:
            try:
                await context.close()
            except Exception:
                pass
        if self._playwright is not None:
            try:
                await self._playwright.stop()
            except Exception:
                pass
            self._playwright = None

    async def is_alive(self, handle: BrowserHandle) -> bool:
        runtime = handle.raw or {}
        return bool(runtime.get("alive"))

    async def new_page(self, handle: BrowserHandle) -> PageHandle:
        self._ensure_alive(handle)
        page = await handle.raw["context"].new_page()
        holder: dict[str, Any] = {"page": page, "handle": handle, "latest_nav": None}

        def _on_response(response: Any) -> None:
            try:
                request = response.request
                if request.resource_type != "document":
                    return
                if response.frame != page.main_frame:
                    return
                headers = {str(k).lower(): str(v) for k, v in response.headers.items()}
                holder["latest_nav"] = NavigationInfo(
                    final_url=response.url,
                    status=response.status,
                    headers=headers,
                    content_type=headers.get("content-type", "text/html"),
                )
            except Exception:
                return

        page.on("response", _on_response)
        return PageHandle(page_id=str(id(page)), raw=holder)

    async def close_page(self, page: PageHandle) -> None:
        raw_page = (page.raw or {}).get("page")
        if raw_page is None:
            return
        try:
            await raw_page.close()
        except Exception:
            pass

    async def goto(self, page: PageHandle, url: str, timeout_s: float) -> NavigationInfo:
        raw = self._page(page)
        try:
            response = await raw.goto(url, timeout=timeout_s * 1000, wait_until="domcontentloaded")
        except Exception as exc:
            self._raise_driver_error(page, exc)
        nav = self._nav(raw, response)
        page.raw["latest_nav"] = nav
        return nav

    async def reload(self, page: PageHandle, timeout_s: float) -> NavigationInfo:
        raw = self._page(page)
        try:
            response = await raw.reload(timeout=timeout_s * 1000, wait_until="domcontentloaded")
        except Exception as exc:
            self._raise_driver_error(page, exc)
        nav = self._nav(raw, response)
        page.raw["latest_nav"] = nav
        return nav

    async def wait_for_selector(self, page: PageHandle, selector: str, timeout_s: float) -> None:
        raw = self._page(page)
        try:
            await raw.wait_for_selector(selector, timeout=timeout_s * 1000)
        except Exception as exc:
            self._raise_driver_error(page, exc, timeout=True)

    async def content(self, page: PageHandle) -> str:
        return await self._retry_navigation(page, lambda raw: raw.content())

    async def screenshot(self, page: PageHandle, *, clip: BBox | None = None) -> bytes:
        raw = self._page(page)
        kwargs: dict[str, Any] = {}
        if clip is not None:
            kwargs["clip"] = {"x": clip.x, "y": clip.y, "width": clip.width, "height": clip.height}
        try:
            return await raw.screenshot(**kwargs)
        except Exception as exc:
            self._raise_driver_error(page, exc)
        raise BrowserCrash("unreachable")

    async def frames(self, page: PageHandle) -> list[FrameInfo]:
        async def _read(raw: Any) -> list[FrameInfo]:
            found: list[FrameInfo] = []
            for frame in raw.frames:
                bbox = None
                try:
                    element = await frame.frame_element()
                    box = await element.bounding_box()
                    if box:
                        bbox = BBox(box["x"], box["y"], box["width"], box["height"])
                except Exception as exc:
                    if is_navigation_race(exc):
                        raise
                    bbox = None
                found.append(FrameInfo(url=frame.url or "", bbox=bbox))
            if not any(item.bbox is not None and "challenges.cloudflare.com" in item.url for item in found):
                for element in await raw.query_selector_all("iframe"):
                    src = await element.get_attribute("src") or ""
                    box = await element.bounding_box()
                    bbox = None if box is None else BBox(box["x"], box["y"], box["width"], box["height"])
                    found.append(FrameInfo(url=src, bbox=bbox))
            return found

        return await self._retry_navigation(page, _read)

    async def click_humanized(self, page: PageHandle, point: Point, *, profile: ClickProfile) -> None:
        raw = self._page(page)
        handle = (page.raw or {}).get("handle")
        state = handle.raw.setdefault("mouse", {}) if handle is not None else {}
        try:
            await human_move_click(raw.mouse, point.x, point.y, state, profile)
        except Exception as exc:
            self._raise_driver_error(page, exc)

    async def current_url(self, page: PageHandle) -> str:
        return self._page(page).url

    async def latest_navigation(self, page: PageHandle) -> NavigationInfo | None:
        latest = (page.raw or {}).get("latest_nav")
        if latest is None:
            return None
        current = self._page(page).url
        return NavigationInfo(
            final_url=current,
            status=latest.status,
            headers=latest.headers,
            content_type=latest.content_type,
        )

    async def wait_ready(self, page: PageHandle, timeout_s: float = 15.0) -> None:
        raw = self._page(page)
        try:
            await raw.wait_for_load_state("domcontentloaded", timeout=timeout_s * 1000)
        except Exception as exc:
            if is_navigation_race(exc):
                return
            self._raise_driver_error(page, exc)

    async def cookies(self, handle: BrowserHandle) -> list[dict[str, str]]:
        self._ensure_alive(handle)
        cookies = await handle.raw["context"].cookies()
        return [{"name": item.get("name", ""), "value": item.get("value", "")} for item in cookies]

    def _page(self, page: PageHandle) -> Any:
        handle = (page.raw or {}).get("handle")
        if handle is not None:
            self._ensure_alive(handle)
        raw = (page.raw or {}).get("page")
        if raw is None:
            raise BrowserCrash("page is gone")
        return raw

    def _ensure_alive(self, handle: BrowserHandle) -> None:
        if not (handle.raw or {}).get("alive"):
            raise BrowserCrash("chrome is not alive")

    def _nav(self, page: Any, response: Any) -> NavigationInfo:
        headers = {}
        status = None
        content_type = "text/html"
        if response is not None:
            status = response.status
            headers = {str(k).lower(): str(v) for k, v in response.headers.items()}
            content_type = headers.get("content-type", content_type)
        return NavigationInfo(final_url=page.url, status=status, headers=headers, content_type=content_type)

    def _raise_driver_error(self, page: PageHandle, exc: Exception, *, timeout: bool = False) -> None:
        handle = (page.raw or {}).get("handle")
        message = str(exc).lower()
        if handle is not None and not (handle.raw or {}).get("alive"):
            raise BrowserCrash(str(exc)) from exc
        if "browser has been closed" in message or "disconnected" in message:
            if handle is not None:
                handle.raw["alive"] = False
            raise BrowserCrash(str(exc)) from exc
        if is_navigation_race(exc):
            raise NavigationRace(str(exc)) from exc
        if timeout or "timeout" in message:
            raise FetchError(ErrorCode.TIMEOUT, str(exc)) from exc
        raise FetchError(ErrorCode.NAVIGATION_ERROR, str(exc)) from exc

    async def _retry_navigation(self, page: PageHandle, action: Any) -> Any:
        import asyncio

        last_error: Exception | None = None
        for _ in range(8):
            raw = self._page(page)
            try:
                return await action(raw)
            except Exception as exc:
                last_error = exc
                if not is_navigation_race(exc):
                    self._raise_driver_error(page, exc)
                await self.wait_ready(page)
                await asyncio.sleep(0.2)
        assert last_error is not None
        raise NavigationRace(str(last_error)) from last_error
