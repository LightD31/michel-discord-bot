"""Shared config, domain exceptions, and Notion-backed autocomplete helpers."""

import os
from collections.abc import Callable, Mapping
from typing import Any

from interactions import AutocompleteContext

from features.confrerie import notion_props as np
from src.core import logging as logutil
from src.core.config import ModuleConfig
from src.core.errors import BotError, NotConnected
from src.discord_ext.messages import guild_id_of
from src.webui.schemas import (
    ModuleHelp,
    SchemaBase,
    enabled_field,
    register_module,
    secret_field,
    ui,
)

logger = logutil.init_logger(__name__)


@register_module("moduleConfrerie")
class ConfrerieConfig(SchemaBase):
    __label__ = "Confrérie"
    __description__ = "Intégration Notion pour la Confrérie de la Plume (textes, défis, éditeurs)."
    __icon__ = "📚"
    __category__ = "Outils"
    __help__ = ModuleHelp(
        "Les textes, auteurs, outils et éditeurs de la Confrérie de la Plume, depuis Notion.",
        ("/texte", "/auteur", "/demande"),
        "Les nouveaux textes et leurs mises à jour sont annoncés, et le récapitulatif se tient à jour.",
    )

    enabled: bool = enabled_field()
    notionSecret: str | None = secret_field(
        "Token de l'intégration Notion",
        description=(
            "Le token secret de l'intégration Notion du serveur, avec laquelle les bases "
            "ci-dessous sont partagées. Sans lui, la Confrérie est en pause."
        ),
        sent_to=(
            "confrerieNotionDbOeuvresId",
            "confrerieNotionDbIdEditorsId",
            "confrerieNotionDbOutilsId",
            "confrerieNotionDbMembresId",
        ),
    )
    confrerieNotionDbOeuvresId: str = ui(
        "Notion DB Œuvres",
        "string",
        required=True,
        description="ID de la base de données Notion pour les œuvres.",
    )
    confrerieNotionDbIdEditorsId: str | None = ui(
        "Notion DB Éditeurs",
        "string",
        description="ID de la base de données Notion pour les éditeurs.",
    )
    confrerieRecapChannelId: str | None = ui(
        "Salon récap",
        "channel",
        description="Salon pour le message de récapitulatif (créé automatiquement).",
    )
    confrerieRecapPinMessage: bool = ui(
        "Épingler le message récap",
        "boolean",
        default=False,
        description="Épingler automatiquement le message de récap.",
    )
    confrerieDefiChannelId: str | None = ui(
        "Salon défis",
        "channel",
        description="Salon où sont annoncées les nouvelles participations aux défis.",
    )
    confrerieNewTextChannelId: str | None = ui(
        "Salon nouveaux textes",
        "channel",
        description="Salon où sont annoncés les textes mis à jour (case « Update » cochée).",
    )
    confrerieTextsUrl: str | None = ui(
        "Lien « tous les textes »",
        "url",
        description=(
            "Lien affiché au-dessus du message de récap (Notion de la "
            "confrérie). Vide = aucune phrase d'introduction."
        ),
    )
    confrerieOwnerId: str | None = ui(
        "Propriétaire",
        "member",
        description=(
            "Le membre propriétaire de la confrérie. Il reçoit en message privé "
            "les fiches à valider (forums, /demande)."
        ),
    )
    confrerieStaffChannelId: str | None = ui(
        "Salon de validation (repli)",
        "channel",
        description=(
            "Salon où envoyer les fiches à valider quand le propriétaire ne peut pas "
            "recevoir de message privé."
        ),
    )
    confrerieTextesForumId: str | None = ui(
        "Forum « textes »",
        "forum",
        description=(
            "Chaque nouveau fil de ce forum devient une fiche à valider (titre, "
            "auteur·ice, tags de genre/type, lien vers le fil). Vide = désactivé."
        ),
    )
    confrerieDefisForumId: str | None = ui(
        "Forum « défis »",
        "forum",
        description=(
            "La première réponse de chaque membre dans un fil de défi (texte long, "
            "fichier ou lien) devient une fiche à valider. Vide = désactivé."
        ),
    )
    confrerieAuthorMap: dict[str, str] = ui(
        "Auteur·ices",
        "keyvaluemap",
        default={},
        description=(
            "Associe un membre au nom d'auteur·ice utilisé dans Notion "
            "(colonne « Auteur »). Sans entrée, le pseudo Discord est proposé."
        ),
        key_label="Membre",
        value_label="Nom dans Notion",
        member_keys=True,
    )
    confrerieNotionDbMembresId: str | None = ui(
        "Notion DB Répertoire des membres",
        "string",
        description="ID de la base « Répertoire des membres » (liens affichés par /auteur).",
    )
    confrerieNotionDbOutilsId: str | None = ui(
        "Notion DB Boîte à outils",
        "string",
        description="ID de la base « Boîte à outils » (commande /outil). Vide = désactivé.",
    )


CONFRERIE = ModuleConfig("moduleConfrerie")

# How long /demande and /editeur keep what a member chose while their modal is open.
PENDING_INPUT_TTL_SECONDS = 15 * 60


class ConfrerieError(BotError):
    """Base exception for Confrérie extension errors (domain-level)."""


class NotionNotConnected(NotConnected):
    """The server hasn't entered its Notion integration's token (P37)."""

    def __init__(self) -> None:
        super().__init__("Notion")


def notion_secret(settings: dict) -> str:
    """The server's Notion token, or ``""``."""
    return str(settings.get("notionSecret") or "").strip()


async def autocomplete_options(
    ctx: AutocompleteContext,
    notion: Callable[[dict], Any],
    db_key: str,
    column: str | Mapping[str, str],
    default: str = "",
) -> None:
    """Answer an autocomplete with the options configured on a Notion column.

    Options come from the live data-source schema, so a genre added or renamed
    in Notion shows up here without a code change. *notion* gives the server's
    client for its settings; the base is ``settings[db_key]``. *column* is the
    column, or the column of each option name (*default* for the others).
    """
    settings = CONFRERIE.get(guild_id_of(ctx))
    if not isinstance(column, str):
        column = column.get(str(ctx.focussed_option.name), default)
    options: list[str] = []
    database_id = settings.get(db_key)
    if database_id:
        try:
            schema = await notion(settings).get_properties_schema(database_id)
            options = np.schema_options(schema, column)
        except Exception as e:  # noqa: BLE001 — an empty list beats a failed interaction
            logger.warning("Options Notion indisponibles pour %s: %s", column, e)
    typed = ctx.input_text.casefold().strip()
    matches = [opt for opt in options if typed in opt.casefold()] if typed else options
    await ctx.send(choices=[{"name": opt[:100], "value": opt[:100]} for opt in matches[:25]])
