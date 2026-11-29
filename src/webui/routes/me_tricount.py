"""« Mon espace », P47: a Tricount group's expenses, not only its balances.

- ``GET /api/me/servers/{id}/tricount/{group}/expenses``: the latest expenses
  (``?all=1``: every one), the active recurring ones, the members by name and
  the categories offered;
- ``POST …/expenses``: « Ajouter une dépense » (``/tricount depense``), shared
  by the members ticked (all of them by default, as the command);
- ``PUT`` / ``DELETE …/expenses/{expense}``: « Modifier » and « Supprimer »
  (``/tricount modifier-depense | supprimer-depense``);
- ``POST …/recurring/{recurring}/stop``: « Arrêter »
  (``/tricount recurrente arreter``).

As the commands: the member must be in the group; an expense changes by its
author or payer, a recurrence stops by its author, and the group's creator or a
server manager (MANAGE_GUILD, read live) may do either for anyone
(:mod:`features.tricount.rules`). Each write is filtered on the group, so an id
from another group changes nothing. The member tier, the session's own user id.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from features.tricount import TricountRepository, is_transfer
from features.tricount.rules import (
    DEFAULT_CATEGORY,
    MAX_AMOUNT,
    guild_categories,
    is_group_creator,
    may_change_expense,
    may_stop_recurring,
)
from src.core import clock
from src.core import logging as logutil
from src.core.permissions import ADMINISTRATOR, MANAGE_GUILD, has_any
from src.webui import member_space
from src.webui.auth import Session
from src.webui.context import WebUIContext
from src.webui.routes.me import require_section
from src.webui.routes.secretsanta import member_names

logger = logutil.init_logger("webui.routes.me_tricount")

# The latest expenses a group shows before « Voir tout ».
LATEST = 10
# « Voir tout » is still bounded: past it, /tricount depenses and the chart.
ALL_LIMIT = 500
MAX_CENTS = MAX_AMOUNT * 100
ID = r"^[1-9][0-9]{0,19}$"
NOT_IN_GROUP = "Il faut être membre du groupe : rejoins-le avec /tricount rejoindre."


class ExpenseBody(BaseModel):
    cents: int = Field(ge=1, le=MAX_CENTS)
    description: str = Field(min_length=1, max_length=100)
    category: str = Field(default=DEFAULT_CATEGORY, max_length=50)
    payer: str = Field(pattern=ID)
    # The members who share it; empty means all of them, as the command.
    participants: list[str] = Field(default_factory=list, max_length=100)


class ExpenseChange(BaseModel):
    cents: int | None = Field(default=None, ge=1, le=MAX_CENTS)
    description: str | None = Field(default=None, min_length=1, max_length=100)
    payer: str | None = Field(default=None, pattern=ID)


def _cents(amount: Any) -> int:
    return round(float(amount or 0) * 100)


def expense_row(expense: dict, user_id: int, group: dict, manager: bool) -> dict[str, Any]:
    return {
        "id": str(expense["_id"]),
        "cents": _cents(expense.get("amount")),
        "description": expense.get("description", ""),
        "category": expense.get("category") or DEFAULT_CATEGORY,
        "payer": str(expense["payer"]),
        "recipient": str(expense["recipient"]) if expense.get("recipient") else None,
        "transfer": is_transfer(expense),
        "shared": len(expense.get("participants") or []),
        "date": clock.as_utc(expense["date"]).isoformat() if expense.get("date") else None,
        "mine": may_change_expense(user_id, group, expense, manager=manager),
    }


def recurring_row(doc: dict, user_id: int, manager: bool) -> dict[str, Any]:
    return {
        "id": str(doc["_id"]),
        "cents": _cents(doc.get("amount")),
        "description": doc.get("description", ""),
        "frequency": doc.get("frequency"),
        "payer": str(doc.get("payer", "")),
        "nextRun": clock.as_utc(doc["next_run"]).isoformat(),
        "mine": may_stop_recurring(user_id, doc, manager=manager),
    }


def create_router(ctx: WebUIContext) -> APIRouter:
    router = APIRouter()

    async def _manager(session: Session, server_id: str, group: dict) -> bool:
        """The group's creator, or a server manager read live (the commands' rule)."""
        if is_group_creator(int(session.user_id), group):
            return True
        access = await ctx.guild_access(session, server_id)
        return access.is_owner or has_any(access.permissions, MANAGE_GUILD | ADMINISTRATOR)

    async def _group(
        session: Session, server_id: str, group_id: str
    ) -> tuple[TricountRepository, dict, bool]:
        """The repository, the group and whether the member manages it; refusals raised."""
        require_section(server_id, "tricount")
        repo = TricountRepository(server_id)
        group = await repo.find_active_group_by_str(group_id)
        if group is None:
            raise HTTPException(status_code=404, detail="Groupe introuvable : recharge la page.")
        manager = await _manager(session, server_id, group)
        if int(session.user_id) not in group["members"] and not manager:
            raise HTTPException(status_code=403, detail=NOT_IN_GROUP)
        return repo, group, manager

    async def _names(server_id: str, ids: set[int]) -> dict[str, str]:
        if not ids or not ctx.bot:
            return {}
        return await ctx.call_bot(
            member_names, ctx.bot, server_id, sorted(ids), what="names for a Tricount group"
        )

    def _payer(
        group: dict, payer: str, detail: str = "Le payeur doit être membre du groupe."
    ) -> int:
        uid = int(payer)
        if uid not in group["members"]:
            raise HTTPException(status_code=422, detail=detail)
        return uid

    async def _editable(
        session: Session, repo: TricountRepository, group: dict, expense_id: str, manager: bool
    ) -> dict:
        expense = await repo.find_expense_in_group(expense_id, group["_id"])
        if expense is None:
            raise HTTPException(status_code=404, detail="Dépense introuvable dans ce groupe.")
        if not may_change_expense(int(session.user_id), group, expense, manager=manager):
            raise HTTPException(
                status_code=403,
                detail="Tu ne peux changer que les dépenses que tu as ajoutées ou payées "
                "(ou celles du groupe si tu l'as créé).",
            )
        return expense

    @router.get("/api/me/servers/{server_id}/tricount/{group_id}/expenses")
    async def api_group_expenses(request: Request, server_id: str, group_id: str, all: int = 0):
        session = await ctx.require_guild_member(request, server_id)
        repo, group, manager = await _group(session, server_id, group_id)
        uid = int(session.user_id)
        expenses = await repo.list_recent_expenses(group["_id"], ALL_LIMIT if all else LATEST)
        recurring = await repo.list_group_recurring(group["_id"])
        ids = set(group["members"]) | {e["payer"] for e in expenses}
        ids |= {e["recipient"] for e in expenses if e.get("recipient")}
        ids |= {r["payer"] for r in recurring if r.get("payer")}
        return JSONResponse(
            {
                "expenses": [expense_row(e, uid, group, manager) for e in expenses],
                "total": await repo.count_group_expenses(group["_id"]),
                "recurring": [recurring_row(r, uid, manager) for r in recurring],
                "self": str(uid),
                "members": [str(m) for m in group["members"]],
                "names": await _names(server_id, {int(i) for i in ids}),
                "categories": guild_categories(server_id),
                "currency": member_space.currency(server_id),
            }
        )

    @router.post("/api/me/servers/{server_id}/tricount/{group_id}/expenses")
    async def api_add_expense(request: Request, server_id: str, group_id: str, body: ExpenseBody):
        session = await ctx.require_guild_member(request, server_id)
        repo, group, _ = await _group(session, server_id, group_id)
        uid = int(session.user_id)
        if uid not in group["members"]:
            raise HTTPException(status_code=403, detail=NOT_IN_GROUP)
        payer = _payer(group, body.payer)
        participants = [int(p) for p in dict.fromkeys(body.participants)] or group["members"]
        if any(p not in group["members"] for p in participants):
            raise HTTPException(
                status_code=422, detail="Seuls les membres du groupe partagent une dépense."
            )
        await repo.add_expense(
            {
                "group_id": group["_id"],
                "group_name": group.get("name", ""),
                "amount": round(body.cents / 100, 2),
                "description": body.description.strip(),
                "category": body.category.strip() or DEFAULT_CATEGORY,
                "payer": payer,
                "added_by": uid,
                "participants": participants,
                "date": clock.now(),
            }
        )
        logger.info(
            "Tricount expense added from « Mon espace » in group %s of %s", group_id, server_id
        )
        return JSONResponse({"status": "ok"})

    @router.put("/api/me/servers/{server_id}/tricount/{group_id}/expenses/{expense_id}")
    async def api_change_expense(
        request: Request, server_id: str, group_id: str, expense_id: str, body: ExpenseChange
    ):
        session = await ctx.require_guild_member(request, server_id)
        repo, group, manager = await _group(session, server_id, group_id)
        expense = await _editable(session, repo, group, expense_id, manager)
        fields: dict[str, Any] = {}
        if body.cents is not None:
            fields["amount"] = round(body.cents / 100, 2)
        if body.description is not None:
            fields["description"] = body.description.strip()
        if body.payer is not None:
            payer = _payer(group, body.payer, "Le nouveau payeur doit être membre du groupe.")
            if payer == expense.get("recipient"):
                raise HTTPException(
                    status_code=422,
                    detail="Un remboursement ne peut pas avoir le même payeur et destinataire.",
                )
            fields["payer"] = payer
        if not fields:
            raise HTTPException(status_code=422, detail="Aucune modification : change un champ.")
        if not await repo.update_expense_fields(expense["_id"], fields, group["_id"]):
            raise HTTPException(status_code=404, detail="Dépense introuvable dans ce groupe.")
        logger.info("Tricount expense %s changed from « Mon espace » in %s", expense_id, server_id)
        return JSONResponse({"status": "ok"})

    @router.delete("/api/me/servers/{server_id}/tricount/{group_id}/expenses/{expense_id}")
    async def api_delete_expense(request: Request, server_id: str, group_id: str, expense_id: str):
        session = await ctx.require_guild_member(request, server_id)
        repo, group, manager = await _group(session, server_id, group_id)
        expense = await _editable(session, repo, group, expense_id, manager)
        if not await repo.delete_expense(expense["_id"], group["_id"]):
            raise HTTPException(status_code=404, detail="Dépense introuvable dans ce groupe.")
        logger.info("Tricount expense %s deleted from « Mon espace » in %s", expense_id, server_id)
        return JSONResponse({"status": "ok"})

    @router.post("/api/me/servers/{server_id}/tricount/{group_id}/recurring/{recurring_id}/stop")
    async def api_stop_recurring(
        request: Request, server_id: str, group_id: str, recurring_id: str
    ):
        session = await ctx.require_guild_member(request, server_id)
        repo, group, manager = await _group(session, server_id, group_id)
        doc = await repo.find_active_recurring(recurring_id)
        if doc is None or doc.get("group_id") != group["_id"]:
            raise HTTPException(status_code=404, detail="Récurrence introuvable ou déjà arrêtée.")
        if not may_stop_recurring(int(session.user_id), doc, manager=manager):
            raise HTTPException(
                status_code=403,
                detail="Seuls son auteur, le créateur du groupe ou un gestionnaire du serveur "
                "peuvent arrêter cette récurrence.",
            )
        if not await repo.stop_recurring(doc["_id"]):
            raise HTTPException(status_code=404, detail="Récurrence introuvable ou déjà arrêtée.")
        logger.info(
            "Recurring expense %s stopped from « Mon espace » in %s", recurring_id, server_id
        )
        return JSONResponse({"status": "ok"})

    return router
