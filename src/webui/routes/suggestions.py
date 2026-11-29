"""The suggestions board on its module page: the staff decide from the dashboard (P44).

``GET /api/servers/{id}/suggestions?status=`` lists the server's suggestions,
newest first: number, title, text, author (« Anonyme » where the server hides
authors), 👍 / 👎 counts (never who voted), status, the staff's reason and
links to the post and its « Discussion » thread. ``can_decide`` says whether
the dashboard user may decide.

``POST …/suggestions/{number}/decide`` takes the same decision as the card's
buttons (:func:`src.discord_ext.suggestions.take_decision`), on the bot loop:
for the staff of Discord, ``is_staff()`` with the module's ``staffRoleId``, read
live on the user's member, on top of the admin tier. Audited.
"""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from features.suggestions import SuggestionsRepository, next_decisions
from src.core import logging as logutil
from src.core.config import ModuleConfig
from src.discord_ext.messages import channel_url, jump_url
from src.discord_ext.staff import is_staff
from src.discord_ext.suggestions import STATUS_LABELS, Decider, take_decision
from src.webui import audit
from src.webui.context import WebUIContext
from src.webui.routes.secretsanta import member_names

logger = logutil.init_logger("webui.routes.suggestions")

SUGGESTIONS = ModuleConfig("moduleSuggestions")
STATUSES = ("pending", "approved", "denied", "implemented")
# A board shows at most this many: older ones stay in the channel.
BOARD_LIMIT = 100


class DecideRequest(BaseModel):
    status: Literal["approved", "denied", "implemented"]
    reason: str | None = Field(default=None, max_length=500)


async def _member(bot: Any, server_id: str, user_id: str) -> Any:
    guild = bot.get_guild(int(server_id))
    if guild is None:
        return None
    try:
        return guild.get_member(int(user_id)) or await guild.fetch_member(int(user_id))
    except Exception as e:
        logger.info("Member %s of %s unreadable: %s", user_id, server_id, e)
        return None


async def may_decide(bot: Any, server_id: str, user_id: str) -> bool:
    """The staff rule of Discord, read live: an administrator or the staff role."""
    settings = SUGGESTIONS.get(server_id)
    member = await _member(bot, server_id, user_id)
    return bool(member is not None and is_staff(member, settings.get("staffRoleId")))


async def board_on_bot(bot: Any, server_id: str, user_id: str, status: str | None) -> dict:
    settings = SUGGESTIONS.get(server_id)
    found = await SuggestionsRepository(server_id).list(status)  # type: ignore[arg-type]
    found = found[:BOARD_LIMIT]
    anonymous = bool(settings.get("anonymous", False))
    names = (
        {}
        if anonymous
        else await member_names(
            bot, server_id, sorted({int(s.author_id) for s in found if s.author_id.isdigit()})
        )
    )
    deciders = await member_names(
        bot,
        server_id,
        sorted({int(s.decided_by) for s in found if s.decided_by and s.decided_by.isdigit()}),
    )
    items = []
    for s in found:
        up, down = s.tally()
        items.append(
            {
                "id": s.id,
                "title": s.title,
                "text": s.text,
                "author": "Anonyme" if anonymous else names.get(s.author_id, s.author_id),
                "status": s.status,
                "status_label": STATUS_LABELS[s.status],
                "up": up,
                "down": down,
                "created_at": s.created_at.isoformat(),
                "reason": s.reason,
                "decided_by": deciders.get(s.decided_by or "", None),
                "next": list(next_decisions(s.status)),
                "url": jump_url(server_id, s.channel_id, s.message_id) if s.message_id else None,
                "thread_url": channel_url(server_id, s.thread_id) if s.thread_id else None,
            }
        )
    return {
        "enabled": bool(settings),
        "can_decide": bool(settings) and await may_decide(bot, server_id, user_id),
        "suggestions": items,
    }


async def decide_on_bot(
    bot: Any, server_id: str, user_id: str, number: int, body: DecideRequest
) -> dict:
    settings = SUGGESTIONS.get(server_id)
    if not settings:
        raise HTTPException(
            status_code=409,
            detail="La boîte à suggestions est désactivée : active le module d'abord.",
        )
    member = await _member(bot, server_id, user_id)
    if member is None or not is_staff(member, settings.get("staffRoleId")):
        raise HTTPException(
            status_code=403,
            detail="Seuls le rôle staff des suggestions et les administrateurs peuvent trancher.",
        )
    guild = bot.get_guild(int(server_id))
    outcome = await take_decision(
        bot,
        SuggestionsRepository(server_id),
        guild_id=server_id,
        guild_name=getattr(guild, "name", None) or "le serveur",
        settings=settings,
        sugg_id=number,
        status=body.status,
        reason=(body.reason or "").strip() or None,
        decider=Decider(user_id, getattr(member, "display_name", None) or user_id),
    )
    if outcome.missing:
        raise HTTPException(status_code=404, detail=f"Suggestion #{number} introuvable.")
    if outcome.suggestion is None:
        label = STATUS_LABELS[outcome.current_status or body.status]
        raise HTTPException(
            status_code=409,
            detail=f"La suggestion #{number} est déjà {label} : actualise la liste.",
        )
    return {"id": number, "status": body.status, "status_label": STATUS_LABELS[body.status]}


def create_router(ctx: WebUIContext) -> APIRouter:
    router = APIRouter()

    @router.get("/api/servers/{server_id}/suggestions")
    async def api_suggestions(request: Request, server_id: str, status: str = ""):
        session = await ctx.require_guild_admin(request, server_id)
        if status and status not in STATUSES:
            raise HTTPException(status_code=422, detail="Statut inconnu.")
        data = await ctx.call_bot(
            board_on_bot,
            ctx.bot,
            server_id,
            str(session.user_id),
            status or None,
            what=f"list the suggestions of {server_id}",
        )
        return JSONResponse(data)

    @router.post("/api/servers/{server_id}/suggestions/{number}/decide")
    async def api_suggestion_decide(
        request: Request, server_id: str, number: int, body: DecideRequest
    ):
        session = await ctx.require_guild_admin(request, server_id)
        result = await ctx.call_bot(
            decide_on_bot,
            ctx.bot,
            server_id,
            str(session.user_id),
            number,
            body,
            what=f"decide a suggestion of {server_id}",
        )
        await audit.record(
            server_id,
            session,
            "suggestion.decide",
            target=f"#{number}",
            details={"status": body.status},
        )
        return JSONResponse(result)

    return router
