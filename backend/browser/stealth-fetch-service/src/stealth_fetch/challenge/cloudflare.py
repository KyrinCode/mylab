"""Cloudflare managed challenge / Turnstile 处理器。

检测与点击点计算可在 FakeDriver 上单测。真正等待与点击留给 PatchrightDriver。
"""

from __future__ import annotations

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


def turnstile_click_point(bbox: BBox, profile: ClickProfile | None = None) -> Point | None:
    """距左边 30px、垂直居中。盒子任一边 < 20px 则跳过。"""
    profile = profile or ClickProfile()
    if bbox.width < profile.min_box_px or bbox.height < profile.min_box_px:
        return None
    return Point(x=bbox.x + profile.offset_from_left_px, y=bbox.y + bbox.height / 2.0)


class CloudflareChallengeHandler:
    vendor = "cloudflare"

    def __init__(self, profile: ClickProfile | None = None) -> None:
        self.profile = profile or ClickProfile()

    async def detect(
        self, driver: BrowserDriver, handle: BrowserHandle
    ) -> ChallengeDetection | None:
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
        current = await driver.current_url(handle)
        html = await driver.content(handle)
        if TURNSTILE_HOST in current or "cf-challenge" in html or "Just a moment" in html:
            return ChallengeDetection(vendor=self.vendor, kind="managed")
        return None

    async def resolve(
        self,
        driver: BrowserDriver,
        handle: BrowserHandle,
        detection: ChallengeDetection,
        ctx: ChallengeContext,
    ) -> ChallengeOutcome:
        # TODO: clock.sleep(~5s)；再取 bbox；click_humanized；等待 challenge_cleared。
        # 骨架阶段：若已有合格 bbox，通过 driver.click_humanized 记下点击，便于 FakeDriver 测试。
        if detection.bbox is not None:
            point = turnstile_click_point(detection.bbox, self.profile)
            if point is None:
                return ChallengeOutcome(
                    cleared=False,
                    vendor=self.vendor,
                    message="turnstile box too small",
                )
            await driver.click_humanized(handle, point, profile=self.profile)
            return ChallengeOutcome(cleared=True, vendor=self.vendor)
        _ = ctx
        return ChallengeOutcome(
            cleared=False,
            vendor=self.vendor,
            message="managed challenge resolve is not implemented in the skeleton",
        )
