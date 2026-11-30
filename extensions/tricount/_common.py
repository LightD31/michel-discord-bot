"""Shared config and constants for the Tricount extension."""

import os

from interactions import Permissions

from features.tricount.rules import (
    DEFAULT_CATEGORIES,
    DEFAULT_CATEGORY,
    MAX_AMOUNT,
    guild_categories,
    is_group_creator,
)
from src.core import logging as logutil
from src.core.config import ModuleConfig
from src.webui.schemas import ModuleHelp, SchemaBase, enabled_field, register_module, ui

DEFAULT_CURRENCY = "€"


@register_module("moduleTricount")
class TricountConfig(SchemaBase):
    __label__ = "Tricount"
    __description__ = "Gestion des dépenses partagées."
    __icon__ = "💰"
    __category__ = "Outils"
    __help__ = ModuleHelp(
        "Les dépenses partagées d'un groupe : qui a payé quoi, et qui doit combien à qui.",
        ("/tricount depense", "/tricount bilan", "/tricount rembourser"),
        "Les dépenses récurrentes s'ajoutent toutes seules, à leur date.",
    )

    enabled: bool = enabled_field()
    tricountCurrency: str = ui(
        "Devise",
        "string",
        default=DEFAULT_CURRENCY,
        description="Symbole de devise utilisé dans les embeds et les graphiques.",
    )
    tricountCategories: list[str] = ui(
        "Catégories disponibles",
        "list",
        description=(
            "Catégories proposées dans l'autocomplete de /tricount depense. Vide = liste par défaut."
        ),
        default=DEFAULT_CATEGORIES,
    )


logger = logutil.init_logger(__name__)
TRICOUNT = ModuleConfig("moduleTricount")


def guild_currency(guild_id: str | int) -> str:
    cfg = TRICOUNT.get(guild_id)
    return cfg.get("tricountCurrency") or DEFAULT_CURRENCY


def may_manage_group(ctx, group: dict) -> bool:
    """The group's creator or a server manager: they may fix anyone's entries in it.

    Without them, an expense or a recurrence only its author can change stays
    on the books once that author leaves.
    """
    return is_group_creator(ctx.author.id, group) or bool(
        ctx.author.has_permission(Permissions.MANAGE_GUILD)
    )


__all__ = [
    "DEFAULT_CATEGORIES",
    "DEFAULT_CATEGORY",
    "DEFAULT_CURRENCY",
    "MAX_AMOUNT",
    "TRICOUNT",
    "TricountConfig",
    "guild_categories",
    "guild_currency",
    "logger",
    "may_manage_group",
]
