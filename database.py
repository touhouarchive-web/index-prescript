"""
database.py
===========
Persistence (aiosqlite) and the tiered Index Research Level progression system.

Progression math is pure Python at the top of the file (no I/O), so it is easy
to test. The ``Database`` class below it owns every SQL statement.
"""

from __future__ import annotations

import asyncio
import math
import os
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import AsyncIterator, Iterable, List, Optional, Tuple

import aiosqlite
from dotenv import load_dotenv

load_dotenv()

# --------------------------------------------------------------------------- #
# TUNABLES (override through .env)
# --------------------------------------------------------------------------- #

DB_PATH = os.getenv("DATABASE_PATH", "").strip() or "prescripts.db"

BASE_XP = 25
URGENT_BASE_XP = 50  # double base XP
STREAK_BONUS_PER_STEP = 5
STREAK_BONUS_CAP = 25
MIN_COMPLETE_SECONDS = 5  # anti-spam: cannot fulfil a Prescript instantly
RECENT_MEMORY = 30  # component IDs remembered per user

URGENT_CHANCE = float(os.getenv("URGENT_CHANCE", "0.15"))
STANDARD_WINDOW_SECONDS = int(float(os.getenv("STANDARD_WINDOW_HOURS", "24")) * 3600)
URGENT_WINDOW_SECONDS = int(float(os.getenv("URGENT_WINDOW_MINUTES", "60")) * 60)

NOTE_MAX_LEN = 200

# --------------------------------------------------------------------------- #
# TIERED PROGRESSION
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class Tier:
    first: int
    last: Optional[int]  # None = open ended
    xp_per_level: int
    rank: str


TIERS: Tuple[Tier, ...] = (
    Tier(1, 4, 50, "Unmarked Citizen"),
    Tier(5, 14, 100, "Proselyte"),
    Tier(15, 29, 150, "Messenger"),
    Tier(30, 49, 250, "Proxy"),
    Tier(50, 74, 375, "Weaver"),
    Tier(75, None, 500, "Oracle's Proxy"),
)


@dataclass(frozen=True)
class LevelInfo:
    level: int
    rank: str
    xp_into_level: int
    xp_for_next: int  # XP required to go from this level to the next
    total_xp: int

    @property
    def fraction(self) -> float:
        return self.xp_into_level / self.xp_for_next if self.xp_for_next else 1.0


def tier_for_level(level: int) -> Tier:
    for tier in TIERS:
        if tier.last is None or level <= tier.last:
            return tier
    return TIERS[-1]


def rank_for_level(level: int) -> str:
    return tier_for_level(level).rank


def xp_to_next_level(level: int) -> int:
    """XP needed to advance from ``level`` to ``level + 1``."""
    return tier_for_level(level).xp_per_level


def total_xp_for_level(level: int) -> int:
    """Cumulative XP required to *reach* ``level`` (level 1 = 0 XP)."""
    total = 0
    for tier in TIERS:
        if level <= tier.first:
            break
        top = level if tier.last is None else min(level, tier.last + 1)
        total += (top - tier.first) * tier.xp_per_level
    return total


def level_from_xp(xp: int) -> LevelInfo:
    xp = max(0, int(xp))
    remaining = xp
    level = 1
    for tier in TIERS:
        if tier.last is None:
            gained = remaining // tier.xp_per_level
            level += gained
            remaining -= gained * tier.xp_per_level
            break
        span = tier.last - tier.first + 1
        segment = span * tier.xp_per_level
        if remaining >= segment:
            remaining -= segment
            level += span
        else:
            gained = remaining // tier.xp_per_level
            level += gained
            remaining -= gained * tier.xp_per_level
            break
    return LevelInfo(level, rank_for_level(level), remaining, xp_to_next_level(level), xp)


def next_promotion(level: int) -> Optional[Tuple[str, int]]:
    """(next rank name, level at which it is reached) or None at the top tier."""
    current = tier_for_level(level)
    idx = TIERS.index(current)
    if idx + 1 >= len(TIERS):
        return None
    nxt = TIERS[idx + 1]
    return nxt.rank, nxt.first


def cloak_length(level: int) -> Tuple[int, str]:
    """Cloak length in cm plus a descriptor. Scales dynamically with level."""
    if level < 5:
        return 0, "No cloak issued"
    cm = min(300, 25 + level * 3)
    if cm < 50:
        label = "Shoulder cape"
    elif cm < 90:
        label = "Waist-length"
    elif cm < 130:
        label = "Knee-length"
    elif cm < 180:
        label = "Ankle-length"
    elif cm < 260:
        label = "Floor-sweeping"
    else:
        label = "Trailing"
    return cm, label


def streak_bonus(streak_before: int) -> int:
    """+5 XP per prior consecutive completion, capped at +25."""
    return min(max(streak_before, 0) * STREAK_BONUS_PER_STEP, STREAK_BONUS_CAP)


# --------------------------------------------------------------------------- #
# DATA CLASSES
# --------------------------------------------------------------------------- #


@dataclass
class UserStats:
    user_id: int
    xp: int
    completed: int
    defied: int
    streak: int
    best_streak: int
    marked: bool

    @property
    def info(self) -> LevelInfo:
        return level_from_xp(self.xp)

    @property
    def standing(self) -> str:
        return "Marked by a Proxy" if self.marked else "In good standing"


@dataclass
class Prescript:
    id: int
    user_id: int
    issuer_id: Optional[int]
    text: str
    mode: str
    urgent: bool
    status: str  # active | completed | defied | superseded | expired | issued
    issued_at: float
    deadline: Optional[float]
    resolved_at: Optional[float]
    note: Optional[str]
    xp_awarded: int


@dataclass
class CompletionResult:
    ok: bool
    code: str  # "ok" or an error code (see bot.ERROR_TEXT)
    prescript: Optional[Prescript] = None
    retry_after: int = 0
    base_xp: int = 0
    bonus_xp: int = 0
    xp_gained: int = 0
    old_info: Optional[LevelInfo] = None
    new_info: Optional[LevelInfo] = None
    user: Optional[UserStats] = None

    @property
    def leveled_up(self) -> bool:
        return bool(self.old_info and self.new_info and self.new_info.level > self.old_info.level)

    @property
    def promoted(self) -> bool:
        return bool(self.old_info and self.new_info and self.new_info.rank != self.old_info.rank)


@dataclass
class DefyResult:
    ok: bool
    code: str
    prescript: Optional[Prescript] = None
    lost_streak: int = 0
    user: Optional[UserStats] = None


# --------------------------------------------------------------------------- #
# DATABASE
# --------------------------------------------------------------------------- #

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    user_id     INTEGER PRIMARY KEY,
    xp          INTEGER NOT NULL DEFAULT 0,
    completed   INTEGER NOT NULL DEFAULT 0,
    defied      INTEGER NOT NULL DEFAULT 0,
    streak      INTEGER NOT NULL DEFAULT 0,
    best_streak INTEGER NOT NULL DEFAULT 0,
    marked      INTEGER NOT NULL DEFAULT 0,
    created_at  REAL    NOT NULL
);

CREATE TABLE IF NOT EXISTS prescripts (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     INTEGER NOT NULL,
    issuer_id   INTEGER,
    text        TEXT    NOT NULL,
    mode        TEXT    NOT NULL,
    urgent      INTEGER NOT NULL DEFAULT 0,
    status      TEXT    NOT NULL DEFAULT 'active',
    issued_at   REAL    NOT NULL,
    deadline    REAL,
    resolved_at REAL,
    note        TEXT,
    xp_awarded  INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_prescripts_user_status ON prescripts (user_id, status, id DESC);

CREATE TABLE IF NOT EXISTS recent_components (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id      INTEGER NOT NULL,
    component_id TEXT    NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_recent_user ON recent_components (user_id, id DESC);
"""


def _to_prescript(row: aiosqlite.Row) -> Prescript:
    return Prescript(
        id=row["id"],
        user_id=row["user_id"],
        issuer_id=row["issuer_id"],
        text=row["text"],
        mode=row["mode"],
        urgent=bool(row["urgent"]),
        status=row["status"],
        issued_at=row["issued_at"],
        deadline=row["deadline"],
        resolved_at=row["resolved_at"],
        note=row["note"],
        xp_awarded=row["xp_awarded"],
    )


def _to_user(row: aiosqlite.Row) -> UserStats:
    return UserStats(
        user_id=row["user_id"],
        xp=row["xp"],
        completed=row["completed"],
        defied=row["defied"],
        streak=row["streak"],
        best_streak=row["best_streak"],
        marked=bool(row["marked"]),
    )


# Error code -> status mapping used when a Prescript is no longer actionable.
_STATUS_ERRORS = {
    "completed": "already_completed",
    "defied": "already_defied",
    "superseded": "superseded",
    "expired": "lapsed",
}


class Database:
    def __init__(self, path: str = DB_PATH) -> None:
        self.path = path
        self.conn: Optional[aiosqlite.Connection] = None
        self._lock = asyncio.Lock()

    # -- lifecycle ---------------------------------------------------------- #

    async def connect(self) -> None:
        Path(self.path).expanduser().resolve().parent.mkdir(parents=True, exist_ok=True)
        self.conn = await aiosqlite.connect(self.path)
        self.conn.row_factory = aiosqlite.Row
        await self.conn.execute("PRAGMA journal_mode=WAL")
        await self.conn.execute("PRAGMA synchronous=NORMAL")
        await self.conn.executescript(SCHEMA)
        await self.conn.commit()

    async def close(self) -> None:
        if self.conn is not None:
            await self.conn.close()
            self.conn = None

    @asynccontextmanager
    async def _tx(self) -> AsyncIterator[aiosqlite.Connection]:
        """Serialised write transaction (one shared connection)."""
        assert self.conn is not None, "Database.connect() was not called"
        async with self._lock:
            try:
                yield self.conn
                await self.conn.commit()
            except BaseException:
                await self.conn.rollback()
                raise

    # -- users -------------------------------------------------------------- #

    @staticmethod
    async def _ensure_user(conn: aiosqlite.Connection, user_id: int) -> UserStats:
        await conn.execute(
            "INSERT OR IGNORE INTO users (user_id, created_at) VALUES (?, ?)", (user_id, time.time())
        )
        cur = await conn.execute("SELECT * FROM users WHERE user_id = ?", (user_id,))
        return _to_user(await cur.fetchone())

    async def get_user(self, user_id: int) -> UserStats:
        async with self._tx() as conn:
            return await self._ensure_user(conn, user_id)

    # -- anti-repetition memory -------------------------------------------- #

    async def get_recent_components(self, user_id: int) -> List[str]:
        assert self.conn is not None
        cur = await self.conn.execute(
            "SELECT component_id FROM recent_components WHERE user_id = ? ORDER BY id DESC LIMIT ?",
            (user_id, RECENT_MEMORY),
        )
        return [row["component_id"] for row in await cur.fetchall()]

    async def add_recent_components(self, user_id: int, component_ids: Iterable[str]) -> None:
        async with self._tx() as conn:
            await conn.executemany(
                "INSERT INTO recent_components (user_id, component_id) VALUES (?, ?)",
                [(user_id, cid) for cid in component_ids],
            )
            await conn.execute(
                """
                DELETE FROM recent_components
                WHERE user_id = ?
                  AND id NOT IN (
                      SELECT id FROM recent_components WHERE user_id = ? ORDER BY id DESC LIMIT ?
                  )
                """,
                (user_id, user_id, RECENT_MEMORY),
            )

    # -- prescripts --------------------------------------------------------- #

    async def create_prescript(
        self, user_id: int, text: str, mode: str, urgent: bool
    ) -> Tuple[Prescript, Optional[int]]:
        """
        Issue a new active Prescript. Any still-active one is closed first:
        lapsed ones become 'expired', live ones become 'superseded'.
        Returns (new prescript, id of the superseded prescript or None).
        """
        now = time.time()
        window = URGENT_WINDOW_SECONDS if urgent else STANDARD_WINDOW_SECONDS
        async with self._tx() as conn:
            await self._ensure_user(conn, user_id)
            await conn.execute(
                "UPDATE prescripts SET status='expired', resolved_at=? "
                "WHERE user_id=? AND status='active' AND deadline < ?",
                (now, user_id, now),
            )
            cur = await conn.execute(
                "SELECT id FROM prescripts WHERE user_id=? AND status='active'", (user_id,)
            )
            old = [r["id"] for r in await cur.fetchall()]
            if old:
                await conn.execute(
                    "UPDATE prescripts SET status='superseded', resolved_at=? "
                    "WHERE user_id=? AND status='active'",
                    (now, user_id),
                )
            cur = await conn.execute(
                "INSERT INTO prescripts (user_id, issuer_id, text, mode, urgent, status, issued_at, deadline) "
                "VALUES (?, ?, ?, ?, ?, 'active', ?, ?)",
                (user_id, user_id, text, mode, int(urgent), now, now + window),
            )
            pid = cur.lastrowid
            cur = await conn.execute("SELECT * FROM prescripts WHERE id=?", (pid,))
            return _to_prescript(await cur.fetchone()), (old[-1] if old else None)

    async def log_issued_prescript(self, target_id: int, issuer_id: int, text: str, mode: str) -> Prescript:
        """Record a context-menu 'Issue Prescript' card. Grants no XP, changes no state."""
        now = time.time()
        async with self._tx() as conn:
            cur = await conn.execute(
                "INSERT INTO prescripts (user_id, issuer_id, text, mode, urgent, status, issued_at, resolved_at) "
                "VALUES (?, ?, ?, ?, 0, 'issued', ?, ?)",
                (target_id, issuer_id, text, mode, now, now),
            )
            cur = await conn.execute("SELECT * FROM prescripts WHERE id=?", (cur.lastrowid,))
            return _to_prescript(await cur.fetchone())

    async def get_active_prescript(self, user_id: int) -> Optional[Prescript]:
        """The user's live Prescript. Lapsed ones are closed lazily and not returned."""
        now = time.time()
        async with self._tx() as conn:
            cur = await conn.execute(
                "SELECT * FROM prescripts WHERE user_id=? AND status='active' ORDER BY id DESC LIMIT 1",
                (user_id,),
            )
            row = await cur.fetchone()
            if row is None:
                return None
            if row["deadline"] is not None and row["deadline"] < now:
                await conn.execute(
                    "UPDATE prescripts SET status='expired', resolved_at=? WHERE id=?", (now, row["id"])
                )
                return None
            return _to_prescript(row)

    @staticmethod
    async def _resolve_target(
        conn: aiosqlite.Connection, user_id: int, prescript_id: Optional[int], now: float
    ) -> Tuple[Optional[Prescript], Optional[str]]:
        """Find the Prescript an action applies to, or return an error code."""
        if prescript_id is None:
            cur = await conn.execute(
                "SELECT * FROM prescripts WHERE user_id=? AND status='active' ORDER BY id DESC LIMIT 1",
                (user_id,),
            )
        else:
            cur = await conn.execute("SELECT * FROM prescripts WHERE id=?", (prescript_id,))
        row = await cur.fetchone()
        if row is None:
            return None, ("none_active" if prescript_id is None else "not_found")
        p = _to_prescript(row)
        if p.user_id != user_id:
            return None, "not_owner"
        if p.status == "issued":
            return None, "not_found"
        if p.status != "active":
            return p, _STATUS_ERRORS.get(p.status, "not_found")
        if p.deadline is not None and now > p.deadline:
            await conn.execute(
                "UPDATE prescripts SET status='expired', resolved_at=? WHERE id=?", (now, p.id)
            )
            return p, "lapsed"
        return p, None

    # -- completion / defiance --------------------------------------------- #

    async def complete_prescript(
        self, user_id: int, prescript_id: Optional[int] = None, note: Optional[str] = None
    ) -> CompletionResult:
        now = time.time()
        async with self._tx() as conn:
            p, error = await self._resolve_target(conn, user_id, prescript_id, now)
            if error:
                return CompletionResult(False, error, prescript=p)
            assert p is not None

            elapsed = now - p.issued_at
            if elapsed < MIN_COMPLETE_SECONDS:
                return CompletionResult(
                    False, "too_soon", prescript=p, retry_after=math.ceil(MIN_COMPLETE_SECONDS - elapsed)
                )

            user = await self._ensure_user(conn, user_id)
            old_info = level_from_xp(user.xp)

            base = URGENT_BASE_XP if p.urgent else BASE_XP
            bonus = streak_bonus(user.streak)
            gained = base + bonus

            new_xp = user.xp + gained
            new_streak = user.streak + 1
            best = max(user.best_streak, new_streak)

            await conn.execute(
                "UPDATE users SET xp=?, completed=completed+1, streak=?, best_streak=?, marked=0 WHERE user_id=?",
                (new_xp, new_streak, best, user_id),
            )
            clean_note = (note or "").strip()[:NOTE_MAX_LEN] or None
            await conn.execute(
                "UPDATE prescripts SET status='completed', resolved_at=?, note=?, xp_awarded=? WHERE id=?",
                (now, clean_note, gained, p.id),
            )
            cur = await conn.execute("SELECT * FROM users WHERE user_id=?", (user_id,))
            updated = _to_user(await cur.fetchone())
            p.status, p.resolved_at, p.note, p.xp_awarded = "completed", now, clean_note, gained
            return CompletionResult(
                True,
                "ok",
                prescript=p,
                base_xp=base,
                bonus_xp=bonus,
                xp_gained=gained,
                old_info=old_info,
                new_info=level_from_xp(updated.xp),
                user=updated,
            )

    async def defy_prescript(self, user_id: int, prescript_id: Optional[int] = None) -> DefyResult:
        now = time.time()
        async with self._tx() as conn:
            p, error = await self._resolve_target(conn, user_id, prescript_id, now)
            if error:
                return DefyResult(False, error, prescript=p)
            assert p is not None

            user = await self._ensure_user(conn, user_id)
            await conn.execute(
                "UPDATE users SET streak=0, defied=defied+1, marked=1 WHERE user_id=?", (user_id,)
            )
            await conn.execute(
                "UPDATE prescripts SET status='defied', resolved_at=? WHERE id=?", (now, p.id)
            )
            cur = await conn.execute("SELECT * FROM users WHERE user_id=?", (user_id,))
            updated = _to_user(await cur.fetchone())
            p.status, p.resolved_at = "defied", now
            return DefyResult(True, "ok", prescript=p, lost_streak=user.streak, user=updated)
