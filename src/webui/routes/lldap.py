"""LLDAP on the dashboard (P45): the linked accounts, « Synchroniser maintenant »,
and a member's own account in « Mon espace ».

The LLDAP client and the lock that keeps two registrations apart live in the
extension, so these routes reach it through :meth:`WebUIContext.extension_method`
(``linked_accounts``, ``run_sync``, ``register_member``), on the bot loop.

- ``GET /api/servers/{id}/lldap/accounts`` and ``POST …/lldap/sync``: the
  command's rule, ADMINISTRATOR or the owner read live (``/lldap`` is
  ADMINISTRATOR), not the dashboard's MANAGE_GUILD. The accounts listed are
  this server's members' only; the LLDAP admin password never leaves the bot.
- ``GET /api/me/servers/{id}/lldap`` and ``POST …``: the member's own account,
  or « Créer mon compte » with ``/inscription``'s rules (a mapped role, read
  live). The temporary password is returned once, never stored or logged.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from features.lldap import describe_report
from src.core import logging as logutil
from src.core.config import ModuleConfig
from src.core.errors import IntegrationError
from src.core.permissions import ADMINISTRATOR, has_any
from src.webui import audit
from src.webui.auth import Session
from src.webui.context import WebUIContext
from src.webui.routes.secretsanta import member_names

logger = logutil.init_logger("webui.routes.lldap")

LLDAP = ModuleConfig("moduleLldap")
# A sync walks every member of every guild sharing the LLDAP server.
SYNC_TIMEOUT_SECONDS = 120.0
NOT_LOADED = "LLDAP n'est pas chargé : recharge l'extension depuis la page Extensions."
UNREACHABLE = "Le serveur LLDAP ne répond pas : vérifie la connexion dans les réglages."


class RegisterRequest(BaseModel):
    email: str = Field(max_length=254)
    username: str | None = Field(default=None, max_length=64)


async def accounts_on_bot(bot: Any, linked: Any, server_id: str) -> list[dict[str, Any]]:
    """This server's members' LLDAP accounts, with their Discord names."""
    try:
        accounts = await linked(server_id)
    except IntegrationError as e:
        logger.info("LLDAP accounts of %s unreadable: %s", server_id, e)
        raise HTTPException(status_code=502, detail=UNREACHABLE) from e
    guild = bot.get_guild(int(server_id))
    ours = [
        a
        for a in accounts
        if str(a["discord_id"]).isdigit()
        and guild is not None
        and guild.get_member(int(a["discord_id"])) is not None
    ]
    names = await member_names(bot, server_id, [int(a["discord_id"]) for a in ours])
    return [
        {"user_id": a["user_id"], "member": names.get(a["discord_id"]), "groups": a["groups"]}
        for a in ours
    ]


async def my_account_on_bot(linked: Any, server_id: str, user_id: str) -> dict[str, Any]:
    try:
        accounts = await linked(server_id)
    except IntegrationError as e:
        raise HTTPException(status_code=502, detail=UNREACHABLE) from e
    mine = next((a for a in accounts if a["discord_id"] == user_id), None)
    return {"account": {"user_id": mine["user_id"], "groups": mine["groups"]} if mine else None}


async def register_on_bot(
    bot: Any, register: Any, server_id: str, user_id: str, body: RegisterRequest
) -> dict[str, Any]:
    guild = bot.get_guild(int(server_id))
    member = None
    if guild is not None:
        member = guild.get_member(int(user_id)) or await guild.fetch_member(int(user_id))
    if member is None:
        raise HTTPException(status_code=403, detail="Tu n'es pas membre de ce serveur.")
    done = await register(server_id, member, body.email, body.username)
    if done.problem:
        raise HTTPException(status_code=409, detail=done.problem)
    return {
        "user_id": done.user_id,
        "password": done.password,
        "login": done.login,
        "service": done.service,
    }


def create_router(ctx: WebUIContext) -> APIRouter:
    router = APIRouter()

    def _method(name: str) -> Any:
        method = ctx.extension_method("moduleLldap", name)
        if method is None:
            raise HTTPException(status_code=503, detail=NOT_LOADED)
        return method

    def _require_on(server_id: str) -> None:
        if not LLDAP.enabled(server_id):
            raise HTTPException(status_code=409, detail="Le module LLDAP est désactivé.")

    async def _require_administrator(session: Session, server_id: str) -> None:
        access = await ctx.guild_access(session, server_id)
        if not (access.is_owner or has_any(access.permissions, ADMINISTRATOR)):
            raise HTTPException(
                status_code=403,
                detail="Comme /lldap, réservé aux administrateurs du serveur.",
            )

    # ── The module page (administrators) ───────────────────────────────

    @router.get("/api/servers/{server_id}/lldap/accounts")
    async def api_lldap_accounts(request: Request, server_id: str):
        session = await ctx.require_guild_admin(request, server_id)
        await _require_administrator(session, server_id)
        _require_on(server_id)
        accounts = await ctx.call_bot(
            accounts_on_bot,
            ctx.bot,
            _method("linked_accounts"),
            server_id,
            what=f"list the LLDAP accounts of {server_id}",
        )
        return JSONResponse({"accounts": accounts})

    @router.post("/api/servers/{server_id}/lldap/sync")
    async def api_lldap_sync(request: Request, server_id: str):
        session = await ctx.require_guild_admin(request, server_id)
        await _require_administrator(session, server_id)
        _require_on(server_id)
        report = await ctx.call_bot(
            _method("run_sync"),
            [server_id],
            what=f"sync LLDAP for {server_id}",
            timeout=SYNC_TIMEOUT_SECONDS,
        )
        logger.info("Guild %s: LLDAP sync from the dashboard by %s", server_id, session.username)
        await audit.record(server_id, session, "lldap.sync")
        return JSONResponse({"report": describe_report(report)})

    # ── « Mon espace » (the member's own account) ──────────────────────

    def _require_section(server_id: str) -> None:
        if not LLDAP.enabled(server_id):
            raise HTTPException(status_code=404, detail="Ce module n'est pas activé ici.")

    @router.get("/api/me/servers/{server_id}/lldap")
    async def api_my_lldap(request: Request, server_id: str):
        session = await ctx.require_guild_member(request, server_id)
        _require_section(server_id)
        data = await ctx.call_bot(
            my_account_on_bot,
            _method("linked_accounts"),
            server_id,
            str(session.user_id),
            what=f"read an LLDAP account of {server_id}",
        )
        return JSONResponse(data)

    @router.post("/api/me/servers/{server_id}/lldap")
    async def api_my_lldap_register(request: Request, server_id: str, body: RegisterRequest):
        session = await ctx.require_guild_member(request, server_id)
        _require_section(server_id)
        created = await ctx.call_bot(
            register_on_bot,
            ctx.bot,
            _method("register_member"),
            server_id,
            str(session.user_id),
            body,
            what=f"create an LLDAP account in {server_id}",
        )
        # Never the password: the member reads it once, on their page.
        logger.info(
            "Guild %s: LLDAP account %s created from « Mon espace »", server_id, created["user_id"]
        )
        return JSONResponse(created)

    return router
