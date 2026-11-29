"""Module pages that show their module (P44): birthdays, the AI ranking, polls, Zevent.

Each was a page of settings and nothing of what the module keeps. Guild admin
tier, read on the bot loop (the names come from the guild):

- ``GET /api/servers/{id}/birthdays``: the next birthdays, as ``/anniversaire
  liste`` lists them to any member (the age only where the year was given and
  not hidden), and how many members set one.
- ``GET /api/servers/{id}/ai/ranking``: the models' ranking from the votes, as
  ``/classement-ia``, and the daily limits. Today's call count is bot-wide (it
  covers every server), so it isn't shown here.
- ``GET /api/servers/{id}/polls``: the running anonymous and ranked polls, with
  how many voted (never who, nor what).
- ``GET /api/servers/{id}/rss/feeds``: each configured feed's last fetch, its
  last error and when a failing one is tried again, as ``/rss liste``;
  ``POST …/rss/{feed}/reset`` forgets what was posted, as ``/rss
  reinitialiser`` (the next cycle re-seeds without posting). Audited.
- ``POST /api/servers/{id}/zevent/final-recap``: what ``/zevent-fin`` does,
  through the extension that holds the tracker
  (:meth:`WebUIContext.extension_method`), for ``MANAGE_GUILD`` as the command.
  Audited.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse

from features.ai import AiGlobalSettings
from features.ai.repository import AiComparisonRepository
from features.ai.stats import compute_model_stats
from features.birthday import BirthdayRepository
from features.birthday.dates import age_on, has_year, upcoming
from features.polls.repository import PollRepository
from features.rss import RssRepository
from features.rss.feeds import iter_feeds
from features.rss.scheduling import next_poll_at, poll_interval
from features.secretsanta.dates import format_exchange_date
from src.core import clock
from src.core import logging as logutil
from src.core.config import ModuleConfig, config_store
from src.discord_ext.messages import jump_url
from src.webui import audit
from src.webui.context import WebUIContext
from src.webui.routes.secretsanta import member_names

logger = logutil.init_logger("webui.routes.module_pages")

BIRTHDAYS_SHOWN = 15
RANKING_SHOWN = 10
POLL_MODES = {"anonymous": "Anonyme", "ranked": "Classement"}


async def birthdays_on_bot(bot: Any, server_id: str) -> dict[str, Any]:
    entries = await BirthdayRepository(server_id).find_all()
    today = clock.local_now().date()
    soon = upcoming(entries, today, BIRTHDAYS_SHOWN)
    names = await member_names(bot, server_id, [entry.user for entry, _ in soon])
    return {
        "total": len(entries),
        "birthdays": [
            {
                "name": names.get(str(entry.user), str(entry.user)),
                "day": day.isoformat(),
                "label": format_exchange_date(day),
                "in_days": (day - today).days,
                "age": age_on(entry.date, day)
                if has_year(entry.date) and not entry.hideyear
                else None,
            }
            for entry, day in soon
        ],
    }


async def ranking_on_bot(server_id: str) -> dict[str, Any]:
    comparisons = await AiComparisonRepository(server_id).list_for_stats()
    stats = compute_model_stats(comparisons)
    limits = AiGlobalSettings.from_config(config_store.get().get("config", {})).limits
    return {
        "voted": len(comparisons),
        "models": [
            {
                "name": s.display_name,
                "wins": s.wins,
                "appearances": s.appearances,
                "votes": s.votes,
                "win_rate": round(s.win_rate, 3),
            }
            for s in stats[:RANKING_SHOWN]
        ],
        "limits": {
            "paused": limits.paused,
            "daily": limits.daily_calls,
            "per_member": limits.user_daily_calls,
        },
    }


async def polls_on_bot(bot: Any, server_id: str) -> dict[str, Any]:
    polls = await PollRepository(server_id).list_open()
    names = await member_names(
        bot, server_id, sorted({int(p.author_id) for p in polls if p.author_id.isdigit()})
    )
    return {
        "polls": [
            {
                "question": p.question,
                "mode": POLL_MODES.get(p.mode, p.mode),
                "author": names.get(p.author_id, p.author_id),
                "options": len(p.options),
                "voters": len(p.votes),
                "closes_at": p.closes_at.isoformat() if p.closes_at else None,
                "url": jump_url(server_id, p.channel_id, p.message_id),
            }
            for p in polls
        ]
    }


RSS = ModuleConfig("moduleRss")


async def feeds_on_bot(server_id: str) -> dict[str, Any]:
    settings = RSS.get(server_id)
    states = await RssRepository(server_id).states()
    interval = poll_interval(settings)
    feeds = []
    for feed_id, cfg in iter_feeds(settings):
        label, url = str(cfg.get("label") or feed_id), str(cfg.get("url") or "")
        state = states.get(feed_id)
        retry = next_poll_at(state, interval) if state and state.last_error else None
        feeds.append(
            {
                "id": feed_id,
                "label": label,
                "url": url,
                "last_poll_at": state.last_poll_at.isoformat()
                if state and state.last_poll_at
                else None,
                "last_error": state.last_error if state else None,
                "failures": state.failures if state else 0,
                "retry_at": retry.isoformat() if retry else None,
                "has_state": state is not None,
            }
        )
    return {"enabled": bool(settings), "feeds": feeds}


async def reset_on_bot(server_id: str, feed_id: str) -> int:
    return await RssRepository(server_id).delete(feed_id)


def create_router(ctx: WebUIContext) -> APIRouter:
    router = APIRouter()

    @router.get("/api/servers/{server_id}/birthdays")
    async def api_birthdays(request: Request, server_id: str):
        await ctx.require_guild_admin(request, server_id)
        data = await ctx.call_bot(
            birthdays_on_bot, ctx.bot, server_id, what=f"list the birthdays of {server_id}"
        )
        return JSONResponse(data)

    @router.get("/api/servers/{server_id}/ai/ranking")
    async def api_ai_ranking(request: Request, server_id: str):
        await ctx.require_guild_admin(request, server_id)
        data = await ctx.call_bot(
            ranking_on_bot, server_id, what=f"rank the AI models of {server_id}"
        )
        return JSONResponse(data)

    @router.get("/api/servers/{server_id}/polls")
    async def api_polls(request: Request, server_id: str):
        await ctx.require_guild_admin(request, server_id)
        data = await ctx.call_bot(
            polls_on_bot, ctx.bot, server_id, what=f"list the polls of {server_id}"
        )
        return JSONResponse(data)

    @router.get("/api/servers/{server_id}/rss/feeds")
    async def api_rss_feeds(request: Request, server_id: str):
        await ctx.require_guild_admin(request, server_id)
        data = await ctx.call_bot(feeds_on_bot, server_id, what=f"read the feeds of {server_id}")
        return JSONResponse(data)

    @router.post("/api/servers/{server_id}/rss/{feed_id}/reset")
    async def api_rss_reset(request: Request, server_id: str, feed_id: str):
        session = await ctx.require_guild_admin(request, server_id)
        if feed_id not in {f for f, _ in iter_feeds(RSS.get(server_id))}:
            raise HTTPException(status_code=404, detail="Ce flux n'est pas dans les réglages.")
        deleted = await ctx.call_bot(
            reset_on_bot, server_id, feed_id, what=f"reset a feed of {server_id}"
        )
        if not deleted:
            raise HTTPException(
                status_code=409, detail="Ce flux n'a encore rien relevé : rien à réinitialiser."
            )
        await audit.record(server_id, session, "rss.reset", target=feed_id)
        return JSONResponse({"reset": feed_id})

    @router.post("/api/servers/{server_id}/zevent/final-recap")
    async def api_zevent_final_recap(request: Request, server_id: str):
        session = await ctx.require_guild_admin(request, server_id)
        if not ModuleConfig("moduleZevent").enabled(server_id):
            raise HTTPException(
                status_code=409, detail="Le module Zevent est désactivé : active-le d'abord."
            )
        publish = ctx.extension_method("moduleZevent", "publish_final_recap")
        if publish is None:
            raise HTTPException(
                status_code=503,
                detail="Le suivi Zevent n'est pas chargé : recharge l'extension depuis la page "
                "Extensions.",
            )
        problem = await ctx.call_bot(publish, server_id, what=f"close the Zevent of {server_id}")
        if problem:
            raise HTTPException(status_code=409, detail=problem)
        logger.info("Zevent final recap of %s published by %s", server_id, session.username)
        await audit.record(server_id, session, "zevent.final_recap")
        return JSONResponse({"published": True})

    return router
