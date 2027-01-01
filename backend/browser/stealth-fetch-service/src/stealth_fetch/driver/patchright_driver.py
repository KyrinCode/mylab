"""Patchright 驱动 stub。

默认启动合同（与 Patchright 最佳实践及本次实测一致）：
- launch_persistent_context(user_data_dir=...)
- channel="chrome"（默认路径已有 Chrome stable 时不必 patchright install chrome）
- 否则设置 executable_path
- headless=False
- no_viewport=True
- 不设置自定义 user_agent，不追加自定义 args
"""

from __future__ import annotations

from stealth_fetch.errors import ErrorCode, FetchError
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


class PatchrightDriver:
    name = "patchright"

    async def launch(self, spec: LaunchSpec) -> BrowserHandle:
        # TODO: 使用 patchright.async_api.async_playwright 启动持久化上下文。
        # from patchright.async_api import async_playwright
        # playwright = await async_playwright().start()
        # context = await playwright.chromium.launch_persistent_context(
        #     user_data_dir=spec.user_data_dir,
        #     channel=None if spec.executable_path else spec.channel,
        #     executable_path=spec.executable_path,
        #     headless=not spec.headed,
        #     no_viewport=spec.no_viewport,
        #     proxy=_proxy_dict(spec.proxy),
        # )
        raise FetchError(ErrorCode.DRIVER_FAILED, "PatchrightDriver is a stub in this design PR")

    async def close(self, handle: BrowserHandle) -> None:
        # TODO: 关闭 context，确保 profile 落盘。
        raise FetchError(ErrorCode.DRIVER_FAILED, "PatchrightDriver is a stub in this design PR")

    async def goto(self, handle: BrowserHandle, url: str, timeout_s: float) -> NavigationInfo:
        raise FetchError(ErrorCode.DRIVER_FAILED, "PatchrightDriver is a stub in this design PR")

    async def content(self, handle: BrowserHandle) -> str:
        raise FetchError(ErrorCode.DRIVER_FAILED, "PatchrightDriver is a stub in this design PR")

    async def screenshot(self, handle: BrowserHandle, *, clip: BBox | None = None) -> bytes:
        raise FetchError(ErrorCode.DRIVER_FAILED, "PatchrightDriver is a stub in this design PR")

    async def cookies(self, handle: BrowserHandle) -> list[Cookie]:
        raise FetchError(ErrorCode.DRIVER_FAILED, "PatchrightDriver is a stub in this design PR")

    async def frames(self, handle: BrowserHandle) -> list[FrameInfo]:
        # TODO: page.frames → frame.url 与 frame_element().bounding_box()
        raise FetchError(ErrorCode.DRIVER_FAILED, "PatchrightDriver is a stub in this design PR")

    async def click_humanized(
        self, handle: BrowserHandle, point: Point, *, profile: ClickProfile
    ) -> None:
        # TODO: 二次 Bézier，18–28 步，8–25ms 抖动，按下 60–120ms。
        raise FetchError(ErrorCode.DRIVER_FAILED, "PatchrightDriver is a stub in this design PR")

    async def current_url(self, handle: BrowserHandle) -> str:
        raise FetchError(ErrorCode.DRIVER_FAILED, "PatchrightDriver is a stub in this design PR")

    async def is_alive(self, handle: BrowserHandle) -> bool:
        # TODO: 检查 context / browser 进程是否还在。
        _ = handle
        return False
