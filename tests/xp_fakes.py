"""One guild's XP repository in memory, for the XP, seasons and profile tests (P50).

What :class:`features.xp.XpRepository` does that a handler relies on: the
award (atomic, with its cooldown), the events log, the rank and season reads,
and the seasons closed once each.
"""

from __future__ import annotations

from typing import Any


class MemoryXp:
    def __init__(
        self,
        users: dict[str, dict] | None = None,
        *,
        ranking: list[tuple[str, int]] | None = None,
        rank: int | None = None,
        season_xp: int = 0,
    ) -> None:
        self.users: dict[str, dict] = dict(users or {})
        self.events: list[tuple] = []
        self.ranking = list(ranking or [])  # the season's (member, xp), best first
        self.rank = rank
        self.season = season_xp
        self.seasons: dict[str, dict[str, Any]] = {}
        self.asked: list[tuple] = []  # the season windows ranked

    async def ensure_collection(self, guild_name: str | None = None) -> bool:
        return False

    async def get_user(self, user_id: str) -> dict | None:
        return self.users.get(user_id)

    async def get_user_rank(self, user_id: str) -> int | None:
        return self.rank

    async def season_xp(self, user_id: str, start: Any, end: Any) -> int:
        return self.season

    async def insert_new_user(self, user_id: str, initial_xp: int, timestamp: float) -> None:
        self.users.setdefault(
            user_id, {"_id": user_id, "xp": initial_xp, "time": timestamp, "msg": 1, "lvl": 0}
        )

    async def award_xp(
        self,
        user_id: str,
        xp_gained: int,
        message_delta: int,
        timestamp: float,
        *,
        min_interval: float | None = None,
    ) -> dict | None:
        user = self.users.get(user_id)
        if user is None or (min_interval is not None and user["time"] > timestamp - min_interval):
            return None
        user["xp"] += xp_gained
        user["msg"] += message_delta
        user["time"] = timestamp
        return dict(user)

    async def log_event(self, user_id: str, xp_gained: int, new_xp: int, at: Any, source: str):
        self.events.append((user_id, xp_gained, source))

    async def set_level(self, user_id: str, level: int) -> None:
        self.users[user_id]["lvl"] = level

    async def get_season(self, key: str) -> dict | None:
        return self.seasons.get(key)

    async def season_ranking(self, start: Any, end: Any, limit: int | None = None) -> list:
        self.asked.append((start, end))
        return self.ranking[:limit]

    async def record_season(self, key: str, label: str, top: list, now: Any) -> bool:
        if key in self.seasons:
            return False
        self.seasons[key] = {"label": label, "top": top}
        return True


__all__ = ["MemoryXp"]
