"""« Mon espace », P47: the member's ZUnivers and Spotify reminders, and « Me retirer ».

- ``GET /api/me/servers/{id}/zunivers`` and its writes: the /journa reminders
  (``/zunivers journa activer | retirer``), the Ninja link and its strategy, and
  the !request subscription with its hours (``/zunivers 247 activer | retirer``),
  plus when the next !request window opens;
- ``GET /api/me/servers/{id}/spotify`` and its writes: the daily vote reminders
  (``/musique rappel activer | retirer``);
- ``POST /api/me/servers/{id}/giveaways/{message}/leave``: the « Se retirer »
  button's update (``GiveawayRepository.remove_entrant``), the announcement
  refreshed as after a click.

Those reminders and the giveaway announcement's refresh live in the extensions,
so the routes reach them through :meth:`WebUIContext.extension_method`, on the
bot loop. As every route of the member space: the member tier, the session's own
user id only (never one from the request), and 404 where the module is off.
"""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, model_validator

from src.core import logging as logutil
from src.webui.context import WebUIContext
from src.webui.routes.me import require_section

logger = logutil.init_logger("webui.routes.me_modules")

NOT_LOADED = "Ce module n'est pas chargé pour le moment : réessaie dans un instant."
GONE = "Rappel introuvable : il a peut-être déjà été retiré. Recharge la page."


class DailyTime(BaseModel):
    hour: int = Field(ge=0, le=23)
    minute: int = Field(ge=0, le=59)


class JournaReminder(DailyTime):
    type: Literal["NORMAL", "HARDCORE", "BOTH"] = "NORMAL"


class NinjaBody(BaseModel):
    enabled: bool
    strategy: str | None = Field(default=None, max_length=64)


class RequestHours(BaseModel):
    start: int | None = Field(default=None, ge=0, le=23)
    end: int | None = Field(default=None, ge=0, le=23)

    @model_validator(mode="after")
    def _both_or_neither(self) -> RequestHours:
        if (self.start is None) != (self.end is None):
            raise ValueError("Indique à la fois le début et la fin, ou aucun des deux.")
        return self


def create_router(ctx: WebUIContext) -> APIRouter:
    router = APIRouter()

    def _method(module: str, name: str) -> Any:
        method = ctx.extension_method(module, name)
        if method is None:
            raise HTTPException(status_code=503, detail=NOT_LOADED)
        return method

    async def _zunivers(name: str, server_id: str, user_id: str, *args: Any) -> Any:
        return await ctx.call_bot(
            _method("moduleZunivers", name),
            server_id,
            user_id,
            *args,
            what=f"ZUnivers settings of a member of {server_id}",
        )

    async def _spotify(name: str, server_id: str, user_id: str, *args: Any) -> Any:
        return await ctx.call_bot(
            _method("moduleSpotify", name),
            server_id,
            user_id,
            *args,
            what=f"vote reminders of a member of {server_id}",
        )

    # --- ZUnivers --------------------------------------------------------

    @router.get("/api/me/servers/{server_id}/zunivers")
    async def api_my_zunivers(request: Request, server_id: str):
        session = await ctx.require_guild_member(request, server_id)
        require_section(server_id, "zunivers")
        user_id = str(session.user_id)
        return JSONResponse(await _zunivers("member_settings", server_id, user_id))

    @router.post("/api/me/servers/{server_id}/zunivers/reminders")
    async def api_add_journa(request: Request, server_id: str, body: JournaReminder):
        session = await ctx.require_guild_member(request, server_id)
        require_section(server_id, "zunivers")
        user_id = str(session.user_id)
        time = await _zunivers(
            "add_member_reminder", server_id, user_id, body.hour, body.minute, body.type
        )
        return JSONResponse({"time": time})

    @router.delete("/api/me/servers/{server_id}/zunivers/reminders")
    async def api_remove_journa(
        request: Request, server_id: str, at: str, type: Literal["NORMAL", "HARDCORE"]
    ):
        session = await ctx.require_guild_member(request, server_id)
        require_section(server_id, "zunivers")
        user_id = str(session.user_id)
        if not await _zunivers("remove_member_reminder", server_id, user_id, at[:40], type):
            raise HTTPException(status_code=404, detail=GONE)
        return JSONResponse({"status": "ok"})

    @router.put("/api/me/servers/{server_id}/zunivers/ninja")
    async def api_my_ninja(request: Request, server_id: str, body: NinjaBody):
        session = await ctx.require_guild_member(request, server_id)
        require_section(server_id, "zunivers")
        user_id = str(session.user_id)
        refused = await _zunivers(
            "set_member_ninja", server_id, user_id, body.enabled, body.strategy
        )
        if refused:
            raise HTTPException(status_code=422, detail=refused)
        return JSONResponse({"status": "ok"})

    @router.put("/api/me/servers/{server_id}/zunivers/requests")
    async def api_my_requests(request: Request, server_id: str, body: RequestHours):
        session = await ctx.require_guild_member(request, server_id)
        require_section(server_id, "zunivers")
        user_id = str(session.user_id)
        hours = await _zunivers("set_member_requests", server_id, user_id, body.start, body.end)
        if hours is None:
            raise HTTPException(
                status_code=409,
                detail="ZeratoR 24/7 n'est pas configuré sur ce serveur : demande à un administrateur.",
            )
        return JSONResponse({"hours": hours})

    @router.delete("/api/me/servers/{server_id}/zunivers/requests")
    async def api_stop_requests(request: Request, server_id: str):
        session = await ctx.require_guild_member(request, server_id)
        require_section(server_id, "zunivers")
        user_id = str(session.user_id)
        await _zunivers("remove_member_requests", server_id, user_id)
        return JSONResponse({"status": "ok"})

    # --- Spotify ---------------------------------------------------------

    @router.get("/api/me/servers/{server_id}/spotify")
    async def api_my_spotify(request: Request, server_id: str):
        session = await ctx.require_guild_member(request, server_id)
        require_section(server_id, "spotify")
        user_id = str(session.user_id)
        return JSONResponse(await _spotify("member_vote_reminders", server_id, user_id))

    @router.post("/api/me/servers/{server_id}/spotify/reminders")
    async def api_add_vote_reminder(request: Request, server_id: str, body: DailyTime):
        session = await ctx.require_guild_member(request, server_id)
        require_section(server_id, "spotify")
        user_id = str(session.user_id)
        time = await _spotify(
            "add_member_vote_reminder", server_id, user_id, body.hour, body.minute
        )
        if time is None:
            raise HTTPException(
                status_code=409,
                detail="Il n'y a pas de vote quotidien sur ce serveur : un administrateur peut "
                "l'activer dans le tableau de bord (Spotify → Vote quotidien).",
            )
        return JSONResponse({"time": time})

    @router.delete("/api/me/servers/{server_id}/spotify/reminders")
    async def api_remove_vote_reminder(request: Request, server_id: str, at: str):
        session = await ctx.require_guild_member(request, server_id)
        require_section(server_id, "spotify")
        user_id = str(session.user_id)
        if not await _spotify("remove_member_vote_reminder", server_id, user_id, at[:40]):
            raise HTTPException(status_code=404, detail=GONE)
        return JSONResponse({"status": "ok"})

    # --- Giveaways -------------------------------------------------------

    @router.post("/api/me/servers/{server_id}/giveaways/{message_id}/leave")
    async def api_leave_giveaway(request: Request, server_id: str, message_id: str):
        session = await ctx.require_guild_member(request, server_id)
        require_section(server_id, "giveaways")
        user_id = str(session.user_id)
        if not message_id.isdigit():
            raise HTTPException(status_code=404, detail="Giveaway introuvable.")
        withdrawn = await ctx.call_bot(
            _method("moduleGiveaway", "withdraw"),
            server_id,
            user_id,
            message_id,
            what=f"withdraw from a giveaway of {server_id}",
        )
        if withdrawn is None:
            raise HTTPException(
                status_code=409,
                detail="Ce giveaway est terminé : il n'y a plus rien à retirer.",
            )
        logger.info(
            "Giveaway %s of %s: a member withdrew from « Mon espace »", message_id, server_id
        )
        return JSONResponse({"withdrawn": withdrawn})

    return router
