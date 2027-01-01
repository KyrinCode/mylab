"""Cloudflare 挑战处理。cf_clearance 出现不等于通过。"""

from __future__ import annotations

import asyncio
import time

from stealth_fetch.driver import BrowserDriver, NavigationRace, is_navigation_race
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
        last_error: BaseException | None = None
        for _ in range(6):
            try:
                return await self._detect_once(driver, page, nav)
            except Exception as exc:
                if not isinstance(exc, NavigationRace) and not is_navigation_race(exc):
                    raise
                last_error = exc
                await driver.wait_ready(page)
        if last_error is not None:
            raise NavigationRace(str(last_error)) from last_error
        return None

    async def _detect_once(
        self, driver: BrowserDriver, page: PageHandle, nav: NavigationInfo | None
    ) -> ChallengeDetection | None:
        html = await driver.content(page)
        url = await driver.current_url(page)
        headers = {k.lower(): v for k, v in (nav.headers if nav else {}).items()}
        status = nav.status if nav else None
        mitigated = headers.get("cf-mitigated", "").lower()
        structural = any(marker in html or marker in url for marker in STRUCTURAL_MARKERS)
        challenge_frame = await self._turnstile_frame(driver, page)
        blocked = mitigated == "block" or (
            status in {403, 503} and "error 1020" in html.lower() and not structural and mitigated != "challenge"
        )
        if blocked:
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
        started = time.monotonic()
        current = detection
        if current.bbox is None:
            current = await self._wait_for_box(driver, page, current)
        if current.kind == "hard_block":
            return ChallengeResult.BLOCKED
        clicked = False
        if current.bbox is not None:
            if self.profile.wait_before_s > 0:
                await asyncio.sleep(self.profile.wait_before_s)
            point = turnstile_click_point(current.bbox, self.profile)
            if point is None:
                return ChallengeResult.FAILED
            try:
                await driver.click_humanized(page, point, profile=self.profile)
            except Exception as exc:
                if not isinstance(exc, NavigationRace) and not is_navigation_race(exc):
                    raise
                await driver.wait_ready(page)
            clicked = True
        deadline = started + self.profile.outcome_wait_s
        while True:
            try:
                again = await self.detect(driver, page, None)
            except Exception as exc:
                if not isinstance(exc, NavigationRace) and not is_navigation_race(exc):
                    raise
                await driver.wait_ready(page)
                if clicked:
                    again = await self.detect(driver, page, None)
                else:
                    raise
            if again is None:
                return ChallengeResult.PASSED
            if again.kind == "hard_block":
                return ChallengeResult.BLOCKED
            if time.monotonic() >= deadline:
                return ChallengeResult.FAILED
            await asyncio.sleep(self.profile.poll_s)

    async def _wait_for_box(
        self, driver: BrowserDriver, page: PageHandle, detection: ChallengeDetection
    ) -> ChallengeDetection:
        deadline = time.monotonic() + self.profile.iframe_wait_s
        current = detection
        while current.bbox is None and time.monotonic() < deadline:
            await asyncio.sleep(self.profile.poll_s)
            found = await self.detect(driver, page, None)
            if found is None:
                return ChallengeDetection(kind=detection.kind)
            if found.kind == "hard_block":
                return found
            current = found
        return current

    async def _turnstile_frame(self, driver: BrowserDriver, page: PageHandle) -> object | None:
        for frame in await driver.frames(page):
            if TURNSTILE_HOST not in frame.url or frame.bbox is None:
                continue
            if turnstile_click_point(frame.bbox, self.profile) is not None:
                return frame
        return None


def _looks_like_content(html: str) -> bool:
    lowered = html.lower()
    return "<form" in lowered or "data-logged-in" in lowered or "<article" in lowered
