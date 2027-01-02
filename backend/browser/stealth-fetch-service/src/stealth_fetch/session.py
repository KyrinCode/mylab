"""会话持久化、profile 锁、常驻浏览器。"""

from __future__ import annotations

import fcntl
import os
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from enum import Enum
from pathlib import Path

from stealth_fetch.driver import BrowserDriver
from stealth_fetch.errors import ErrorCode, FetchError
from stealth_fetch.models import BrowserHandle, LaunchSpec, Session, SessionState

SYSTEM_PROFILE_MARKERS = (
    "Library/Application Support/Google/Chrome",
    ".config/google-chrome",
)


class BrowserHealth(str, Enum):
    HEALTHY = "healthy"
    UNHEALTHY = "unhealthy"
    RELAUNCHING = "relaunching"


@dataclass
class WarmBrowser:
    handle: BrowserHandle
    fetch_count: int = 0
    health: BrowserHealth = BrowserHealth.HEALTHY


class ProfileLock:
    def __init__(self, profile_dir: Path) -> None:
        self.path = profile_dir / ".stealth.lock"
        self._fh: int | None = None

    def acquire(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(self.path, os.O_CREAT | os.O_RDWR, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            os.close(fd)
            raise FetchError(ErrorCode.INVALID_REQUEST, f"profile is locked: {self.path.parent}") from exc
        self._fh = fd

    def release(self) -> None:
        if self._fh is not None:
            fcntl.flock(self._fh, fcntl.LOCK_UN)
            os.close(self._fh)
            self._fh = None


class SessionManager:
    def __init__(
        self,
        driver: BrowserDriver,
        *,
        profile_root: str | Path,
        state_path: str | Path,
        recycle_after_fetches: int | None = None,
        cooldown_s: float = 1800.0,
        proxy: str | None = None,
        headed: bool = True,
        channel: str = "chrome",
        executable_path: str | None = None,
        chromium_sandbox: bool = True,
    ) -> None:
        self.driver = driver
        self.profile_root = Path(profile_root).resolve()
        self.state_path = Path(state_path)
        self.recycle_after_fetches = recycle_after_fetches
        self.cooldown_s = cooldown_s
        self.proxy = proxy
        self.headed = headed
        self.channel = channel
        self.executable_path = executable_path
        self.chromium_sandbox = chromium_sandbox
        self._warm: dict[str, WarmBrowser] = {}
        self._locks: dict[str, ProfileLock] = {}
        self.profile_root.mkdir(parents=True, exist_ok=True)
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def register(self, session_id: str, site_id: str, credential_ref: str | None = None) -> Session:
        profile = self._profile_dir(session_id)
        session = Session(
            session_id=session_id,
            site_id=site_id,
            user_data_dir=str(profile),
            credential_ref=credential_ref or f"{site_id}/{session_id}",
        )
        self._save(session)
        return session

    def list(self) -> list[Session]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM sessions ORDER BY created_at").fetchall()
        return [self._row_to_session(row) for row in rows]

    def get(self, session_id: str, *, check_cooldown: bool = True) -> Session:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM sessions WHERE session_id=?", (session_id,)).fetchone()
        if row is None:
            raise FetchError(ErrorCode.INVALID_REQUEST, f"unknown session: {session_id}")
        session = self._row_to_session(row)
        now = datetime.now(timezone.utc)
        if session.cooldown_until and session.cooldown_until > now:
            session.state = SessionState.COOLDOWN
            if check_cooldown:
                raise FetchError(ErrorCode.SESSION_COOLDOWN, f"session {session_id} is cooling down")
            return session
        if session.state is SessionState.COOLDOWN:
            session.state = SessionState.READY
            session.cooldown_until = None
            self._save(session)
        return session

    def save(self, session: Session) -> None:
        self._save(session)

    def mark_needs_login(self, session: Session) -> None:
        session.state = SessionState.NEEDS_LOGIN
        self._save(session)

    def mark_ready(self, session: Session) -> None:
        session.state = SessionState.READY
        session.consecutive_failures = 0
        session.last_success_at = datetime.now(timezone.utc)
        self._save(session)

    def mark_failure(self, session: Session) -> None:
        session.consecutive_failures += 1
        self._save(session)

    def enter_cooldown(self, session: Session) -> None:
        session.state = SessionState.COOLDOWN
        session.cooldown_until = datetime.now(timezone.utc) + timedelta(seconds=self.cooldown_s)
        session.consecutive_failures += 1
        self._save(session)

    def lock_profile(self, session: Session) -> None:
        lock = self._locks.get(session.session_id)
        if lock is None:
            lock = ProfileLock(Path(session.user_data_dir))
            lock.acquire()
            self._locks[session.session_id] = lock

    async def acquire_browser(self, session: Session) -> BrowserHandle:
        self.lock_profile(session)
        warm = self._warm.get(session.session_id)
        if warm is not None:
            alive = await self.driver.is_alive(warm.handle)
            stale = (
                self.recycle_after_fetches is not None
                and warm.fetch_count >= self.recycle_after_fetches
            )
            if (not alive) or warm.health is BrowserHealth.UNHEALTHY or stale:
                warm.health = BrowserHealth.RELAUNCHING
                await self._drop(session.session_id)
                warm = None
        if warm is None:
            handle = await self.driver.launch(
                LaunchSpec(
                    user_data_dir=session.user_data_dir,
                    proxy=self.proxy,
                    headed=self.headed,
                    channel=self.channel,
                    executable_path=self.executable_path,
                    chromium_sandbox=self.chromium_sandbox,
                )
            )
            warm = WarmBrowser(handle=handle)
            self._warm[session.session_id] = warm
        return warm.handle

    async def release_browser(self, session_id: str) -> None:
        warm = self._warm.get(session_id)
        if warm is None:
            return
        warm.fetch_count += 1
        if not await self.driver.is_alive(warm.handle):
            warm.health = BrowserHealth.UNHEALTHY
            return
        warm.health = BrowserHealth.HEALTHY

    async def mark_browser_unhealthy(self, session_id: str) -> None:
        warm = self._warm.get(session_id)
        if warm is not None:
            warm.health = BrowserHealth.UNHEALTHY

    def health_of(self, session_id: str) -> BrowserHealth | None:
        warm = self._warm.get(session_id)
        return None if warm is None else warm.health

    async def close_all(self) -> None:
        for session_id in list(self._warm):
            await self._drop(session_id)
        for lock in self._locks.values():
            lock.release()
        self._locks.clear()

    def _profile_dir(self, session_id: str) -> Path:
        path = (self.profile_root / session_id).resolve()
        _assert_safe_profile(path, self.profile_root)
        path.mkdir(parents=True, exist_ok=True)
        return path

    async def _drop(self, session_id: str) -> None:
        warm = self._warm.pop(session_id, None)
        if warm is None:
            return
        try:
            await self.driver.close(warm.handle)
        except Exception:
            pass
        if await self.driver.is_alive(warm.handle):
            raise FetchError(ErrorCode.INTERNAL, "browser process did not exit")

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS sessions (
                    session_id TEXT PRIMARY KEY,
                    site_id TEXT NOT NULL,
                    user_data_dir TEXT NOT NULL,
                    credential_ref TEXT,
                    state TEXT NOT NULL,
                    cooldown_until TEXT,
                    consecutive_failures INTEGER NOT NULL,
                    last_success_at TEXT,
                    created_at TEXT NOT NULL,
                    fetch_count INTEGER NOT NULL
                )
                """
            )

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.state_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _save(self, session: Session) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO sessions VALUES (?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(session_id) DO UPDATE SET
                    site_id=excluded.site_id,
                    user_data_dir=excluded.user_data_dir,
                    credential_ref=excluded.credential_ref,
                    state=excluded.state,
                    cooldown_until=excluded.cooldown_until,
                    consecutive_failures=excluded.consecutive_failures,
                    last_success_at=excluded.last_success_at,
                    fetch_count=excluded.fetch_count
                """,
                (
                    session.session_id,
                    session.site_id,
                    session.user_data_dir,
                    session.credential_ref,
                    session.state.value,
                    session.cooldown_until.isoformat() if session.cooldown_until else None,
                    session.consecutive_failures,
                    session.last_success_at.isoformat() if session.last_success_at else None,
                    session.created_at.isoformat(),
                    session.fetch_count,
                ),
            )

    def _row_to_session(self, row: sqlite3.Row) -> Session:
        return Session(
            session_id=row["session_id"],
            site_id=row["site_id"],
            user_data_dir=row["user_data_dir"],
            credential_ref=row["credential_ref"],
            state=SessionState(row["state"]),
            cooldown_until=_parse_dt(row["cooldown_until"]),
            consecutive_failures=row["consecutive_failures"],
            last_success_at=_parse_dt(row["last_success_at"]),
            created_at=_parse_dt(row["created_at"]) or datetime.now(timezone.utc),
            fetch_count=row["fetch_count"],
        )


def _parse_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    return datetime.fromisoformat(value)


def _assert_safe_profile(path: Path, root: Path) -> None:
    text = str(path)
    if any(marker in text for marker in SYSTEM_PROFILE_MARKERS):
        raise FetchError(ErrorCode.INVALID_REQUEST, "refusing system Chrome profile path")
    if root not in path.parents and path != root:
        raise FetchError(ErrorCode.INVALID_REQUEST, "profile must live under profile_root")
