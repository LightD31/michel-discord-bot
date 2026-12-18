"""Shared constants, config, dataclasses, and persistence helpers for the MDI extension."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Any

from features.mdi import TeamRef
from src.core import logging as logutil
from src.core.config import ModuleConfig, global_config
from src.core.default_urls import RAIDERIO_API, url_or_default
from src.webui.schemas import (
    ModuleHelp,
    SchemaBase,
    enabled_field,
    register_module,
    register_section,
    ui,
)

# ── Module config (Web UI schema) ─────────────────────────────────────────────

MODULE_KEY = "moduleMDI"
DEFAULT_EVENT_SLUG = "mdi-midnight-season-1"
DEFAULT_TEAM_SLUG = "mandatory"


@register_module(MODULE_KEY)
class MDIConfig(SchemaBase):
    __label__ = "MDI Tracker (Raider.IO)"
    __description__ = (
        "Suivi automatique du tournoi Mythic Dungeon International via Raider.IO "
        "(par défaut équipe Mandatory)."
    )
    __icon__ = "🐉"
    __category__ = "Esport & Jeux"
    __help__ = ModuleHelp(
        "Le suivi du Mythic Dungeon International (Raider.IO).",
        (),
        "Le planning, les matchs en direct et les résultats de l'équipe suivie sont publiés et mis à jour.",
    )

    enabled: bool = enabled_field()
    notificationChannelId: str | None = ui(
        "Salon notifications",
        "channel",
        description="Salon où sont publiés le planning épinglé et les messages de match.",
    )
    eventSlug: str = ui(
        "Slug de l'événement",
        "string",
        default=DEFAULT_EVENT_SLUG,
        description="Slug Raider.IO de l'événement (ex: mdi-midnight-season-1).",
    )
    teamSlug: str = ui(
        "Slug de l'équipe suivie",
        "string",
        default=DEFAULT_TEAM_SLUG,
        description="Slug Raider.IO de l'équipe à suivre.",
    )
    pinSchedule: bool = ui(
        "Épingler le planning",
        "boolean",
        default=True,
        description="Épingle le message de planning au salon de notifications.",
    )
    pingRoleId: str | None = ui(
        "Rôle à mentionner",
        "role",
        description="Rôle mentionné quand un nouveau match commence (optionnel).",
        role_use="mention",
    )
    iconUrl: str | None = ui(
        "Icône des embeds",
        "url",
        description=(
            "Icône affichée à côté du nom de l'événement dans les embeds "
            "(logo Raider.IO par exemple). Vide = aucune icône."
        ),
    )


@register_section("raiderio")
class RaiderIoSection(SchemaBase):
    """Raider.IO, where the MDI tracker reads the brackets: one for every guild."""

    __label__ = "Raider.IO"
    __icon__ = "🐉"

    apiUrl: str = ui(
        "URL de l'API",
        "url",
        default=RAIDERIO_API,
        description="API de Raider.IO. Vide = l'adresse officielle.",
    )
    webUrl: str | None = ui(
        "URL du site",
        "url",
        description=(
            "Site de Raider.IO (https://raider.io) : les embeds du suivi MDI renvoient "
            "vers la page de l'événement. Vide = aucun lien."
        ),
    )


logger = logutil.init_logger(__name__)
MDI = ModuleConfig(MODULE_KEY)


def _raiderio() -> dict[str, Any]:
    section = global_config().get("raiderio")
    return section if isinstance(section, dict) else {}


def raiderio_api_url() -> str:
    """The Raider.IO API base (global ``raiderio.apiUrl``), read at use."""
    return url_or_default(_raiderio(), "apiUrl", RAIDERIO_API).rstrip("/")


def raiderio_web_url() -> str:
    """The Raider.IO site (global ``raiderio.webUrl``), for links; empty when unset."""
    return str(_raiderio().get("webUrl") or "").rstrip("/")


# ── Constants ────────────────────────────────────────────────────────────────

SCHEDULE_INTERVAL_MINUTES = 5.0
LIVE_INTERVAL_MINUTES = 1.0
# The pinned schedule message, in ``bot_messages`` (src.core.message_refs).
SCHEDULE_SLOT = "mdi:schedule"


from features.mdi.lines import (  # noqa: E402 — the status emojis live with the lines
    STATUS_EMOJI_LIVE,
    STATUS_EMOJI_SCHEDULED,
    STATUS_EMOJI_TERMINAL_LOSS,
    STATUS_EMOJI_TERMINAL_NEUTRAL,
    STATUS_EMOJI_TERMINAL_WIN,
)

# ── Dataclasses ───────────────────────────────────────────────────────────────


@dataclass
class GuildConfig:
    """Parsed per-guild module config."""

    notification_channel_id: str | None
    event_slug: str
    team_slug: str
    pin_schedule: bool
    ping_role_id: str | None
    icon_url: str | None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> GuildConfig:
        notif = (data.get("notificationChannelId") or "") or None
        return cls(
            notification_channel_id=notif,
            event_slug=(data.get("eventSlug") or DEFAULT_EVENT_SLUG).strip() or DEFAULT_EVENT_SLUG,
            team_slug=(data.get("teamSlug") or DEFAULT_TEAM_SLUG).strip().lower()
            or DEFAULT_TEAM_SLUG,
            pin_schedule=bool(data.get("pinSchedule", True)),
            ping_role_id=(data.get("pingRoleId") or "") or None,
            icon_url=(data.get("iconUrl") or "") or None,
        )


@dataclass
class GuildState:
    """In-memory state for one guild."""

    server_id: str
    guild_config: GuildConfig
    notification_channel: Any = None
    # The schedule message last rendered, to skip an unchanged render.
    schedule_message: Any = None
    tracked_team: TeamRef | None = None
    schedule_last_hash: str | None = None
    matches: dict[int, dict[str, Any]] = field(default_factory=dict)
    """match_id -> persisted document fields {channel_id, message_id, last_hash, terminal, ...}"""


__all__ = [
    "DEFAULT_EVENT_SLUG",
    "DEFAULT_TEAM_SLUG",
    "GuildConfig",
    "GuildState",
    "LIVE_INTERVAL_MINUTES",
    "MDIConfig",
    "MODULE_KEY",
    "RaiderIoSection",
    "SCHEDULE_INTERVAL_MINUTES",
    "SCHEDULE_SLOT",
    "STATUS_EMOJI_LIVE",
    "STATUS_EMOJI_SCHEDULED",
    "STATUS_EMOJI_TERMINAL_LOSS",
    "STATUS_EMOJI_TERMINAL_NEUTRAL",
    "STATUS_EMOJI_TERMINAL_WIN",
    "MDI",
    "logger",
    "raiderio_api_url",
    "raiderio_web_url",
]
