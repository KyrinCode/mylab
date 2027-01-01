"""Cloudflare managed challenge / Turnstile 处理器。

检测与点击点计算可在 FakeDriver 上单测。真正等待与点击留给 PatchrightDriver。
硬拦截（Sorry, you have been blocked / 1020）与软失败（超时未过挑战）分开。
"""

from __future__ import annotations

from stealth_fetch.errors import ErrorCode
from stealth_fetch.models import (
    BBox,
    BrowserHandle,
    ChallengeDetection,
    ChallengeOutcome,
    ClickProfile,
    Point,
)
from stealth_fetch.protocols import BrowserDriver, ChallengeContext

TURNSTILE_HOST = "challenges.cloudflare.com"
HARD_BLOCK_MARKERS = (
    "Sorry, you have been blocked",
    "you have been blocked",
    "Error 1020",
    "error code: 1020",
)


def turnstile_click_point(bbox: BBox, profile: ClickProfile | None = None) -> Point | None:
    """距左边 30px、垂直居中。盒子任一边 < 20px 则跳过。"""
    profile = profile or ClickProfile()
    if bbox.width < profile.min_box_px or bbox.height < profile.min_box_px:
        return None
    return Point(x=bbox.x + profile.offset_from_left_px, y=bbox.y + bbox.height / 2.0)


def is_hard_block(html: str, url: str = "") -> bool:
    blob = f"{url}\n{html}"
    return any(marker.lower() in blob.lower() for marker in HARD_BLOCK_MARKERS)


class CloudflareChallengeHandler:
    vendor = "cloudflare"

    def __init__(self, profile: ClickProfile | None = None) -> None:
        self.profile = profile or ClickProfile()

    async def detect(
        self, driver: BrowserDriver, handle: BrowserHandle
    ) -> ChallengeDetection | None:
        html = await driver.content(handle)
        current = await driver.current_url(handle)
        if is_hard_block(html, current):
            return ChallengeDetection(vendor=self.vendor, kind="hard_block", fail_kind="hard")
        frames = await driver.frames(handle)
        for frame in frames:
            if TURNSTILE_HOST not in frame.url or frame.bbox is None:
                continue
            point = turnstile_click_point(frame.bbox, self.profile)
            if point is None:
                continue
            return ChallengeDetection(
                vendor=self.vendor,
                kind="turnstile",
                frame_url=frame.url,
                bbox=frame.bbox,
            )
        if TURNSTILE_HOST in current or "cf-challenge" in html or "Just a moment" in html:
            return ChallengeDetection(vendor=self.vendor, kind="managed", fail_kind="soft")
        return None

    async def resolve(
        self,
        driver: BrowserDriver,
        handle: BrowserHandle,
        detection: ChallengeDetection,
        ctx: ChallengeContext,
    ) -> ChallengeOutcome:
        if detection.fail_kind == "hard" or detection.kind == "hard_block":
            return ChallengeOutcome(
                cleared=False,
                vendor=self.vendor,
                error_code=ErrorCode.BLOCKED,
                message="hard block; do not retry",
                fail_kind="hard",
            )
        # TODO: clock.sleep(~5s)；再取 bbox；click_humanized；等待 challenge_cleared。
        # 软失败：超时未解除时由编排器 wait + reload，默认再试 1 次。
        if detection.bbox is not None:
            point = turnstile_click_point(detection.bbox, self.profile)
            if point is None:
                return ChallengeOutcome(
                    cleared=False,
                    vendor=self.vendor,
                    error_code=ErrorCode.CHALLENGE_FAILED,
                    message="turnstile box too small",
                    fail_kind="soft",
                )
            await driver.click_humanized(handle, point, profile=self.profile)
            return ChallengeOutcome(cleared=True, vendor=self.vendor)
        _ = ctx
        return ChallengeOutcome(
            cleared=False,
            vendor=self.vendor,
            error_code=ErrorCode.CHALLENGE_FAILED,
            message="managed challenge resolve is not implemented in the skeleton",
            fail_kind="soft",
        )
