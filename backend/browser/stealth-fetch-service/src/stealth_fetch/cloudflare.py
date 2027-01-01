"""Cloudflare managed challenge / Turnstile。只处理这一个厂商。"""

from __future__ import annotations

from stealth_fetch.driver import BrowserDriver
from stealth_fetch.errors import ErrorCode
from stealth_fetch.models import (
    BBox,
    BrowserHandle,
    ChallengeDetection,
    ChallengeOutcome,
    ClickProfile,
    Point,
)

TURNSTILE_HOST = "challenges.cloudflare.com"
HARD_BLOCK_MARKERS = (
    "Sorry, you have been blocked",
    "you have been blocked",
    "Error 1020",
    "error code: 1020",
)


def turnstile_click_point(bbox: BBox, profile: ClickProfile | None = None) -> Point | None:
    profile = profile or ClickProfile()
    if bbox.width < profile.min_box_px or bbox.height < profile.min_box_px:
        return None
    return Point(x=bbox.x + profile.offset_from_left_px, y=bbox.y + bbox.height / 2.0)


def is_hard_block(html: str, url: str = "") -> bool:
    blob = f"{url}\n{html}".lower()
    return any(marker.lower() in blob for marker in HARD_BLOCK_MARKERS)


class CloudflareChallenge:
    def __init__(self, profile: ClickProfile | None = None) -> None:
        self.profile = profile or ClickProfile()

    async def detect(self, driver: BrowserDriver, handle: BrowserHandle) -> ChallengeDetection | None:
        html = await driver.content(handle)
        current = await driver.current_url(handle)
        if is_hard_block(html, current):
            return ChallengeDetection(kind="hard_block", fail_kind="hard")
        for frame in await driver.frames(handle):
            if TURNSTILE_HOST not in frame.url or frame.bbox is None:
                continue
            if turnstile_click_point(frame.bbox, self.profile) is None:
                continue
            return ChallengeDetection(kind="turnstile", bbox=frame.bbox)
        if TURNSTILE_HOST in current or "cf-challenge" in html or "Just a moment" in html:
            return ChallengeDetection(kind="managed", fail_kind="soft")
        return None

    async def resolve(
        self, driver: BrowserDriver, handle: BrowserHandle, detection: ChallengeDetection
    ) -> ChallengeOutcome:
        if detection.fail_kind == "hard":
            return ChallengeOutcome(
                cleared=False,
                error_code=ErrorCode.BLOCKED,
                message="hard block",
                fail_kind="hard",
            )
        if detection.bbox is not None:
            point = turnstile_click_point(detection.bbox, self.profile)
            if point is None:
                return ChallengeOutcome(
                    cleared=False,
                    error_code=ErrorCode.CHALLENGE_FAILED,
                    fail_kind="soft",
                )
            await driver.click_humanized(handle, point, profile=self.profile)
            return ChallengeOutcome(cleared=True)
        return ChallengeOutcome(
            cleared=False,
            error_code=ErrorCode.CHALLENGE_FAILED,
            message="challenge not cleared",
            fail_kind="soft",
        )
