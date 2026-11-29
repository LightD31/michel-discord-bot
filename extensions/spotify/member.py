"""MemberMixin — a member's daily vote reminders, from « Mon espace » (P47).

The reminders live in the extension's memory between saves
(``ServerData.reminders``), so the dashboard reaches them through these
methods (:meth:`WebUIContext.extension_method`), on the bot loop. Each change
is the one ``/musique rappel activer | retirer`` makes, then the same save.
"""

from __future__ import annotations

from typing import Any

from src.core import clock

from ._base import SpotifyBase
from ._common import SERVERS


class MemberMixin(SpotifyBase):
    """The member's own vote reminders, for the dashboard."""

    async def member_vote_reminders(self, guild_id: str, user_id: str) -> dict[str, Any]:
        """Whether the server votes daily, and the times *user_id* is reminded at."""
        server = SERVERS.get(str(guild_id))
        if server is None:  # enabled since the load: nothing is kept for it yet
            return {"dailyVote": False, "reminders": []}
        await self.ensure_state(server)
        uid = int(user_id)
        mine = sorted(moment for moment, holders in server.reminders.items() if uid in holders)
        return {
            "dailyVote": server.daily_vote,
            "reminders": [
                {"at": moment.isoformat(), "time": f"{clock.to_local(moment):%H:%M}"}
                for moment in mine
            ],
        }

    async def add_member_vote_reminder(
        self, guild_id: str, user_id: str, hour: int, minute: int
    ) -> str | None:
        """``/musique rappel activer``; its time, or ``None`` without a daily vote."""
        server = SERVERS.get(str(guild_id))
        if server is None or not server.daily_vote:
            return None
        await self.ensure_state(server)
        moment = clock.next_at_local(hour, minute)
        server.reminders.setdefault(moment, set()).add(int(user_id))
        await self.save_reminders(server)
        return f"{clock.to_local(moment):%H:%M}"

    async def remove_member_vote_reminder(self, guild_id: str, user_id: str, at: str) -> bool:
        """``/musique rappel retirer`` for the reminder of *at* (as listed)."""
        server = SERVERS.get(str(guild_id))
        if server is None:
            return False
        await self.ensure_state(server)
        uid = int(user_id)
        for moment, holders in list(server.reminders.items()):
            if moment.isoformat() == at and uid in holders:
                holders.discard(uid)
                if not holders:
                    del server.reminders[moment]
                await self.save_reminders(server)
                return True
        return False
