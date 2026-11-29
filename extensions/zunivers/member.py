"""MemberMixin — a member's ZUnivers settings, read and changed from « Mon espace » (P47).

The /journa reminders, the Ninja link and the !request subscription live in the
extension's memory between saves (``GuildState``), so the dashboard reaches
them through these methods (:meth:`WebUIContext.extension_method`), on the bot
loop. Each change is the one its command makes: ``/zunivers journa activer |
retirer`` and ``/zunivers 247 activer | retirer``, then the same save.
"""

from __future__ import annotations

from typing import Any

from features.coloc.constants import ReminderType
from features.zerator247 import (
    RequestReminderRepository,
    RequestSubscription,
    Zerator247Client,
    Zerator247Error,
    describe_cycle,
)
from src.core import clock

from ._base import ZuniversBase
from ._common import ZUNIVERS, logger, ninja_config
from .ninja import ninja_strategies
from .zerator247 import _site_url

# What « Mon espace » offers, as /zunivers journa activer's "type".
KINDS: dict[str, tuple[ReminderType, ...]] = {
    "NORMAL": (ReminderType.NORMAL,),
    "HARDCORE": (ReminderType.HARDCORE,),
    "BOTH": (ReminderType.NORMAL, ReminderType.HARDCORE),
}


def _wall(moment: Any) -> str:
    return f"à {clock.to_local(moment):%H:%M}"


class MemberMixin(ZuniversBase):
    """The member's own reminders, Ninja link and 24/7 hours, for the dashboard."""

    async def member_settings(self, guild_id: str, user_id: str) -> dict[str, Any]:
        """Everything /zunivers keeps for *user_id* here, and when the next !request opens."""
        state = await self._state(guild_id)
        uid = str(user_id)
        reminders = sorted(state.reminders.get_user_reminders(uid))
        subscription = state.request_subscriptions.get(uid)
        ninja_on = bool(ninja_config().get("webUrl"))
        site = _site_url(ZUNIVERS.get(guild_id))
        window = None
        if site:
            try:
                window = describe_cycle(await Zerator247Client(site).get_cycle(), when=_wall)
            except Zerator247Error as e:
                logger.debug("ZeratoR 24/7 status unavailable for the member space: %s", e)
        return {
            "reminders": [
                {
                    "at": moment.isoformat(),
                    "time": f"{clock.to_local(moment):%H:%M}",
                    "type": kind.value,
                }
                for moment, kind in reminders
            ],
            "ninja": {
                "available": ninja_on,
                "enabled": state.reminders.wants_ninja_link(uid),
                "strategy": state.reminders.ninja_strategy(uid),
                "strategies": (
                    [{"id": st.id, "label": st.label} for st in await ninja_strategies()]
                    if ninja_on
                    else []
                ),
            },
            "requests": {
                "available": site is not None,
                "subscribed": subscription is not None,
                "start": subscription.start_hour if subscription else None,
                "end": subscription.end_hour if subscription else None,
                "hours": subscription.describe_hours() if subscription else None,
                "status": window,
            },
        }

    async def add_member_reminder(
        self, guild_id: str, user_id: str, hour: int, minute: int, kind: str
    ) -> str:
        """``/zunivers journa activer``: the next *hour*:*minute*, then every day. Its time."""
        state = await self._state(guild_id)
        uid = str(user_id)
        moment = clock.next_at_local(hour, minute)
        mine = set(state.reminders.get_user_reminders(uid))
        for reminder_type in KINDS[kind]:
            if (moment, reminder_type) not in mine:
                state.reminders.add_reminder(moment, uid, reminder_type)
        await state.storage.save_reminders(state.reminders)
        return f"{clock.to_local(moment):%H:%M}"

    async def remove_member_reminder(self, guild_id: str, user_id: str, at: str, kind: str) -> bool:
        """``/zunivers journa retirer`` for the reminder of *at* (as listed) and *kind*."""
        state = await self._state(guild_id)
        uid = str(user_id)
        for moment, reminder_type in state.reminders.get_user_reminders(uid):
            if moment.isoformat() == at and reminder_type.value == kind:
                state.reminders.remove_reminder(moment, uid, reminder_type)
                await state.storage.save_reminders(state.reminders)
                return True
        return False

    async def set_member_ninja(
        self, guild_id: str, user_id: str, enabled: bool, strategy: str | None
    ) -> str | None:
        """The Ninja link of every reminder, and its strategy (``None``: Ninja's default).

        Returns why it was refused (a strategy Ninja doesn't list), or ``None``.
        """
        if strategy:
            known = await ninja_strategies()
            if known and strategy not in {st.id for st in known}:
                labels = ", ".join(st.label for st in known)
                return f"Stratégie « {strategy} » inconnue. Choix possibles : {labels}."
        state = await self._state(guild_id)
        uid = str(user_id)
        state.reminders.set_ninja_link(uid, enabled)
        state.reminders.set_ninja_strategy(uid, strategy or None)
        await state.storage.save_reminders(state.reminders)
        return None

    async def set_member_requests(
        self, guild_id: str, user_id: str, start: int | None, end: int | None
    ) -> str | None:
        """``/zunivers 247 activer``; how its hours read, or ``None`` without a 24/7 site."""
        if not _site_url(ZUNIVERS.get(guild_id)):
            return None
        state = await self._state(guild_id)
        subscription = RequestSubscription(str(user_id), start, end)
        await RequestReminderRepository(state.guild_id).save(subscription)
        state.request_subscriptions[subscription.user_id] = subscription
        return subscription.describe_hours()

    async def remove_member_requests(self, guild_id: str, user_id: str) -> bool:
        """``/zunivers 247 retirer``."""
        state = await self._state(guild_id)
        uid = str(user_id)
        removed = await RequestReminderRepository(state.guild_id).delete(uid)
        state.request_subscriptions.pop(uid, None)
        return bool(removed)
