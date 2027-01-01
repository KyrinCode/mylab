"""Cloudflare 挑战处理。cf_clearance 出现不等于通过。"""

from __future__ import annotations

import asyncio

from stealth_fetch.driver import BrowserDriver
from stealth_fetch.models import (
    BBox,
    ChallengeDetection,
    ChallengeResult,
    ClickProfile,
    NavigationInfo,
    PageHandle,
    Point,
)

TURNSTILE_HOST = "challenges.cloudflare.com"
STRUCTURAL_MARKERS = ("_cf_chl_opt", "challenge-platform", "__cf_chl_rt_tk", "cf-mitigated")


def turnstile_click_point(bbox: BBox, profile: ClickProfile | None = None) -> Point | None:
    profile = profile or ClickProfile()
    if bbox.width < profile.min_box_px or bbox.height < profile.min_box_px:
        return None
    return Point(x=bbox.x + profile.offset_from_left_px, y=bbox.y + bbox.height / 2.0)


class CloudflareChallenge:
    def __init__(self, profile: ClickProfile | None = None) -> None:
        self.profile = profile or ClickProfile()

    async def detect(
        self, driver: BrowserDriver, page: PageHandle, nav: NavigationInfo | None = None
    ) -> ChallengeDetection | None:
        html = await driver.content(page)
        url = await driver.current_url(page)
        headers = {k.lower(): v for k, v in (nav.headers if nav else {}).items()}
        status = nav.status if nav else None
        mitigated = headers.get("cf-mitigated", "").lower()
        structural = any(marker in html or marker in url for marker in STRUCTURAL_MARKERS)
        challenge_frame = None
        for frame in await driver.frames(page):
            if TURNSTILE_HOST in frame.url and frame.bbox is not None:
                if turnstile_click_point(frame.bbox, self.profile) is not None:
                    challenge_frame = frame
                    break
        blocked = status in {403, 503} and (structural or mitigated == "block" or "error 1020" in html.lower())
        if blocked or mitigated == "block":
            return ChallengeDetection(kind="hard_block")
        if challenge_frame is not None:
            kind = "widget" if _looks_like_content(html) else "interstitial"
            return ChallengeDetection(kind=kind, bbox=challenge_frame.bbox)
        if mitigated == "challenge" or structural or (status in {403, 503} and TURNSTILE_HOST in html):
            return ChallengeDetection(kind="interstitial")
        return None

    async def resolve(
        self,
        driver: BrowserDriver,
        page: PageHandle,
        detection: ChallengeDetection,
        nav: NavigationInfo | None = None,
    ) -> ChallengeResult:
        if detection.kind == "hard_block":
            return ChallengeResult.BLOCKED
        if detection.bbox is not None:
            point = turnstile_click_point(detection.bbox, self.profile)
            if point is None:
                return ChallengeResult.FAILED
            await driver.click_humanized(page, point, profile=self.profile)
        await asyncio.sleep(0)  # 真驱动在此等待挑战脚本跑完
        again = await self.detect(driver, page, None)
        if again is None:
            return ChallengeResult.PASSED
        if again.kind == "hard_block":
            return ChallengeResult.BLOCKED
        return ChallengeResult.FAILED


def _looks_like_content(html: str) -> bool:
    lowered = html.lower()
    return "<form" in lowered or "data-logged-in" in lowered or "<article" in lowered
