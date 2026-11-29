"""Config, constants, and small shared helpers for the Zevent extension."""

import asyncio
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from features.zevent.stats import (
    DEFAULT_GOALS_COUNT,
    DEFAULT_OFFLINE_FACTOR,
    DEFAULT_PLANNING_COUNT,
    DEFAULT_PROGRESS_WEIGHT,
    DEFAULT_TOP_DONATIONS_COUNT,
    DEFAULT_VELOCITY_WEIGHT,
)
from src.core import logging as logutil
from src.core.config import ModuleConfig, global_config
from src.webui.schemas import (
    ModuleHelp,
    SchemaBase,
    enabled_field,
    register_module,
    register_section,
    ui,
)

logger = logutil.init_logger(__name__)


@register_module("moduleZevent")
class ZeventConfig(SchemaBase):
    __label__ = "Zevent"
    __description__ = (
        "Message de suivi du Zevent dans ce serveur, et son événement Discord. "
        "L'édition suivie se règle dans la section globale « Zevent »."
    )
    __icon__ = "🎉"
    __category__ = "Événements"
    __help__ = ModuleHelp(
        "Le suivi du Zevent sur ce serveur.",
        (),
        "Le total des dons, les streamers et les objectifs se mettent à jour pendant l'événement.",
    )

    enabled: bool = enabled_field()
    zeventChannelId: str = ui(
        "Salon",
        "channel",
        required=True,
        description="Salon où le message de suivi est posté (créé automatiquement).",
    )
    zeventPinMessage: bool = ui(
        "Épingler le message de suivi",
        "boolean",
        default=False,
        description="Épingler automatiquement le message de suivi.",
    )
    zeventManageDiscordEvent: bool = ui(
        "Créer un événement Discord",
        "boolean",
        default=False,
        description=(
            "Publier l'édition suivie comme événement programmé du serveur "
            "(dates, phase en cours, total récolté). Nécessite la chaîne Twitch ou "
            "le site de l'édition (section globale « Zevent »), qui sert de lieu."
        ),
    )


@register_section("zevent")
class ZeventSection(SchemaBase):
    """The edition the bot tracks: one for every guild where the module is on."""

    __label__ = "Zevent"
    __description__ = (
        "Édition suivie par le bot, commune à tous les serveurs où le module est activé. "
        "Lue au chargement de l'extension, qui se recharge quand la section est enregistrée."
    )
    __icon__ = "🎉"

    zeventApiUrl: str = ui(
        "URL de l'API Zevent",
        "url",
        required=True,
        description=(
            "API officielle du Zevent (https://zevent.fr/api/) : streamers en direct et "
            "cagnotte. Vide = données indisponibles dans le suivi."
        ),
    )
    zeventStreamlabsApiUrl: str = ui(
        "URL Streamlabs",
        "url",
        required=True,
        description=(
            "URL de l'API Streamlabs Charity de l'équipe suivie, "
            "ex. https://streamlabscharity.com/api/v1/teams/@<equipe>/<campagne>."
        ),
    )
    zeventTwitchUrl: str | None = ui(
        "Chaîne Twitch de l'événement",
        "url",
        description=(
            "Lien « Regarder sur Twitch » affiché pendant le concert. Vide = aucun lien affiché."
        ),
    )
    zeventWebsiteUrl: str | None = ui(
        "Site de l'événement",
        "url",
        description=(
            "Lieu de l'événement Discord une fois le marathon lancé : chaque "
            "streamer diffuse alors sur sa propre chaîne, le site est le point "
            "de rassemblement. Vide = la chaîne Twitch reste utilisée."
        ),
    )
    zeventStatsSiteUrl: str | None = ui(
        "Site des statistiques",
        "url",
        description=(
            "Site du projet communautaire de statistiques (planning, répartition "
            "LAN/à distance, donation goals), dont les données alimentent le "
            "suivi. Affiché comme lien dans l'événement Discord. Vide = aucun lien."
        ),
    )
    zeventLogoUrl: str | None = ui(
        "Logo du suivi",
        "url",
        description=(
            "Image affichée en vignette du message de suivi (un PNG carré). Vide = pas de vignette."
        ),
    )
    zeventEventCoverUrl: str | None = ui(
        "Image de couverture de l'événement",
        "url",
        description=(
            "Bannière de l'événement Discord (800x320 recommandé). "
            "Vide = aucune image de couverture."
        ),
    )
    zeventStatsApiUrl: str = ui(
        "URL de l'API statistiques",
        "url",
        required=True,
        description=(
            "Base de l'API EvenMoreStats servant le planning et la répartition "
            "LAN/à distance (sans slash final). Vide = planning et LAN indisponibles."
        ),
    )
    zeventStatsEventId: str | None = ui(
        "Identifiant de l'édition",
        "string",
        description=(
            "UUID de l'édition sur l'API statistiques. Vide = détection automatique "
            "(édition en cours, sinon la prochaine)."
        ),
    )
    zeventEventName: str | None = ui(
        "Nom affiché de l'édition",
        "string",
        description=("Titre de l'embed principal. Vide = nom renvoyé par l'API statistiques."),
    )
    zeventEventStartDate: str | None = ui(
        "Début de l'événement",
        "string",
        description=(
            "Forcer la date/heure de début du concert pré-événement "
            "(ISO 8601, ex: 2026-09-03T18:00:00+00:00). "
            "Vide = déduit de l'API statistiques."
        ),
    )
    zeventMainEventStartDate: str | None = ui(
        "Début du Zevent",
        "string",
        description=(
            "Forcer la date/heure de début du Zevent principal (ISO 8601). "
            "Vide = déduit de l'API statistiques."
        ),
    )
    zeventEventEndDate: str | None = ui(
        "Fin de l'événement",
        "string",
        description=(
            "Forcer la date/heure de fin de l'édition (ISO 8601), utilisée par "
            "l'événement Discord. Vide = déduit de l'API statistiques."
        ),
    )
    zeventUpdateInterval: int = ui(
        "Intervalle de mise à jour (secondes)",
        "number",
        ge=10,
        le=3600,
        description="Fréquence de mise à jour du message en secondes. Nécessite un redémarrage.",
        default=30,
    )
    zeventGoalsProgressWeight: float = ui(
        "Poids de la progression (donation goals)",
        "number",
        ge=0,
        le=10,
        default=1.0,
        step=0.1,
        description=(
            "Arbitre le classement des « Prochains donation goals » entre notoriété "
            "et imminence. 0 = uniquement les plus gros collecteurs ; 1 = équilibré ; "
            "au-delà, priorité croissante aux objectifs sur le point d'être atteints."
        ),
    )
    zeventGoalsOfflineFactor: float = ui(
        "Pénalité hors ligne (donation goals)",
        "number",
        ge=0,
        le=1,
        default=DEFAULT_OFFLINE_FACTOR,
        step=0.1,
        description=(
            "Multiplie le score des streamers hors ligne dans « Prochains donation "
            "goals ». 1 = ignorer le statut du live ; 0 = faire passer tous les "
            "streamers en direct devant."
        ),
    )
    zeventMetricsBaseUrl: str | None = ui(
        "URL du cache de métriques",
        "url",
        description=(
            "Base des fichiers de métriques par édition (sans slash final), qui "
            "servent la comparaison avec les années précédentes dans les paliers. "
            "Vide = aucune comparaison affichée."
        ),
    )
    zeventCompareEventId: str | None = ui(
        "Édition de référence",
        "string",
        description=(
            "UUID de l'édition à laquelle se comparer. Vide = détection automatique "
            "(la précédente édition de la même série qui publie des métriques)."
        ),
    )
    zeventGoalsCount: int = ui(
        "Nombre de donation goals affichés",
        "number",
        ge=0,
        le=25,
        default=DEFAULT_GOALS_COUNT,
        description=(
            "Combien d'objectifs afficher dans « Prochains donation goals ». "
            "0 masque complètement l'embed. Le champ Discord étant plafonné à "
            "1024 caractères, un nombre élevé peut être réduit à l'affichage."
        ),
    )
    zeventShowOfflineStreamers: bool = ui(
        "Afficher les streamers hors-ligne",
        "boolean",
        default=True,
        description=(
            "Lister aussi les streamers hors-ligne dans « présents sur place » "
            "et « participants à distance ». Désactivé, seuls les streamers en "
            "direct apparaissent. Sans effet sur le récapitulatif final, qui "
            "liste tout le monde."
        ),
    )
    zeventPlanningCount: int = ui(
        "Nombre d'évènements du planning affichés",
        "number",
        ge=0,
        le=25,
        default=DEFAULT_PLANNING_COUNT,
        description=(
            "Combien d'évènements afficher dans « Prochains évènements ». "
            "0 masque complètement l'embed. Chaque entrée occupant un champ "
            "Discord, un nombre élevé peut être réduit à l'affichage."
        ),
    )
    zeventTopDonationsCount: int = ui(
        "Nombre de streamers dans le top donations",
        "number",
        ge=0,
        le=25,
        default=DEFAULT_TOP_DONATIONS_COUNT,
        description=(
            "Combien de streamers afficher dans « Top Donations par streamer ». "
            "0 masque complètement l'embed. Le champ Discord étant plafonné à "
            "1024 caractères, un nombre élevé peut être réduit à l'affichage."
        ),
    )
    zeventGoalsVelocityWeight: float = ui(
        "Poids de la vitesse (donation goals)",
        "number",
        ge=0,
        le=10,
        default=DEFAULT_VELOCITY_WEIGHT,
        step=0.1,
        description=(
            "Remonte les objectifs sur le point de tomber au rythme actuel des dons "
            "— typiquement quand une communauté se mobilise pour en faire tomber un. "
            "0 = ignorer la vitesse ; 2 = un objectif imminent pèse autant qu'une "
            "cagnotte cent fois plus grosse."
        ),
    )
    zeventMilestoneInterval: int = ui(
        "Intervalle des paliers (dons)",
        "number",
        ge=1000,
        le=10_000_000,
        description="Montant entre chaque notification de palier de dons.",
        default=100000,
    )


ZEVENT = ModuleConfig("moduleZevent")
# The tracked edition is one for the whole bot (global section ``zevent``),
# read when the extension loads; saving the section reloads it (GLOBAL_SECTIONS).
_cfg = global_config().get("zevent") or {}


def _parse_event_dt(iso_str: str) -> datetime | None:
    """Parse a configured override, or ``None`` when unset/unparseable."""
    if not iso_str:
        return None
    try:
        parsed = datetime.fromisoformat(iso_str)
    except ValueError:
        logger.warning(f"Zevent: date de configuration illisible ({iso_str!r}), ignorée.")
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


# The official API: who is live, and the total (global « Zevent » section).
API_URL = _cfg.get("zeventApiUrl") or ""
# Planning and the LAN/remote split still come from the same community project
# (zevent.gdoc.fr) the tracker has always used; only its API moved hosts, from
# zevent-api.gdoc.fr (now 404) to an EvenMoreStats-hosted backend. That base URL
# is set in the global « Zevent » section — the site itself is the data's source,
# so that is what the embeds credit.
STATS_API_URL = (_cfg.get("zeventStatsApiUrl") or "").rstrip("/")
STATS_EVENT_ID = _cfg.get("zeventStatsEventId") or ""
# Served from the project's object-storage cache, not its API host, and static
# once an edition is over — so reading it costs the community project nothing.
METRICS_BASE_URL = (_cfg.get("zeventMetricsBaseUrl") or "").rstrip("/")
COMPARE_EVENT_ID = _cfg.get("zeventCompareEventId") or ""
EVENT_NAME = _cfg.get("zeventEventName") or ""
# Set in the global « Zevent » section — no team URL is baked into the code.
STREAMLABS_API_URL = _cfg.get("zeventStreamlabsApiUrl", "")
TWITCH_URL = _cfg.get("zeventTwitchUrl", "")
# Lieu de l'événement Discord après le concert d'ouverture; voir
# `features.zevent.discord_event.event_location`.
WEBSITE_URL = _cfg.get("zeventWebsiteUrl") or ""
# Le site du projet communautaire derrière STATS_API_URL : c'est lui que le
# suivi crédite, l'API n'étant que sa façade.
STATS_SITE_URL = _cfg.get("zeventStatsSiteUrl") or ""

# Uploaded once to the Discord event; unset simply means no cover image.
EVENT_COVER_URL = _cfg.get("zeventEventCoverUrl") or ""
# The tracker's thumbnail, by URL (P43): an attached file made every update an
# edit, since a file can't be compared with what the message shows.
LOGO_URL = _cfg.get("zeventLogoUrl") or ""


def _parse_at_least(value: object, default: int, name: str, minimum: int) -> int:
    """Read a whole number the tracker divides or waits by, never below *minimum*."""
    try:
        number = int(float(value))  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return default
    if number < minimum:
        logger.warning(f"Zevent: {name} trop petit ({number}), {minimum} utilisé.")
        return minimum
    return number


# A Task every 0 s would spin, and a milestone of 0 divides by zero.
UPDATE_INTERVAL = _parse_at_least(
    _cfg.get("zeventUpdateInterval", 30), 30, "intervalle de mise à jour", minimum=10
)
MILESTONE_INTERVAL = _parse_at_least(
    _cfg.get("zeventMilestoneInterval", 100000), 100000, "intervalle des paliers", minimum=1000
)


def _parse_weight(value: object, default: float, name: str, maximum: float | None = None) -> float:
    """Read one goals-ranking knob, falling back on an unusable setting."""
    try:
        weight = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return default
    if weight < 0:
        logger.warning(f"Zevent: {name} négatif ({weight}), 0 utilisé.")
        return 0.0
    if maximum is not None and weight > maximum:
        logger.warning(f"Zevent: {name} au-delà de {maximum} ({weight}), {maximum} utilisé.")
        return maximum
    return weight


GOALS_PROGRESS_WEIGHT = _parse_weight(
    _cfg.get("zeventGoalsProgressWeight", DEFAULT_PROGRESS_WEIGHT),
    DEFAULT_PROGRESS_WEIGHT,
    "poids de progression",
)


def _parse_count(value: object, default: int, name: str, maximum: int) -> int:
    """Read a whole-number display limit, falling back on an unusable setting."""
    try:
        count = int(float(value))  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return default
    if count < 0:
        logger.warning(f"Zevent: {name} négatif ({count}), 0 utilisé.")
        return 0
    if count > maximum:
        logger.warning(f"Zevent: {name} au-delà de {maximum} ({count}), {maximum} utilisé.")
        return maximum
    return count


# Discord allows 25 fields per embed; beyond that the 1024-character field cap
# truncates anyway, so there is nothing to gain from a larger setting.
GOALS_COUNT = _parse_count(
    _cfg.get("zeventGoalsCount", DEFAULT_GOALS_COUNT),
    DEFAULT_GOALS_COUNT,
    "nombre de donation goals",
    maximum=25,
)
# Même plafond que les donation goals : Discord n'accepte que 25 champs par
# embed, et le budget de 6000 caractères mord bien avant.
SHOW_OFFLINE_STREAMERS = bool(_cfg.get("zeventShowOfflineStreamers", True))

PLANNING_COUNT = _parse_count(
    _cfg.get("zeventPlanningCount", DEFAULT_PLANNING_COUNT),
    DEFAULT_PLANNING_COUNT,
    "nombre d'évènements du planning",
    maximum=25,
)
# Une seule ligne par streamer, toutes dans le même champ : c'est le plafond
# de 1024 caractères qui mord en premier, d'où la même limite haute.
TOP_DONATIONS_COUNT = _parse_count(
    _cfg.get("zeventTopDonationsCount", DEFAULT_TOP_DONATIONS_COUNT),
    DEFAULT_TOP_DONATIONS_COUNT,
    "nombre de streamers du top donations",
    maximum=25,
)
GOALS_VELOCITY_WEIGHT = _parse_weight(
    _cfg.get("zeventGoalsVelocityWeight", DEFAULT_VELOCITY_WEIGHT),
    DEFAULT_VELOCITY_WEIGHT,
    "poids de vitesse",
)
GOALS_OFFLINE_FACTOR = _parse_weight(
    _cfg.get("zeventGoalsOfflineFactor", DEFAULT_OFFLINE_FACTOR),
    DEFAULT_OFFLINE_FACTOR,
    "pénalité hors ligne",
    maximum=1.0,
)

# Set only to pin the countdown by hand; otherwise the dates come from the
# stats API's event schedule (`schedule.start` / `schedule_raising.start`).
EVENT_START_OVERRIDE = _parse_event_dt(_cfg.get("zeventEventStartDate") or "")
MAIN_EVENT_START_OVERRIDE = _parse_event_dt(_cfg.get("zeventMainEventStartDate") or "")
# The end only feeds the Discord scheduled event; unset, it comes from the
# stats API's `schedule.end`, and failing that from a duration past the start.
EVENT_END_OVERRIDE = _parse_event_dt(_cfg.get("zeventEventEndDate") or "")

# Last resort only: no override configured *and* the stats API unreachable on a
# cold start. Once the API answers, its schedule wins over these.
FALLBACK_EVENT_START = datetime(2026, 9, 3, 18, 0, 0, tzinfo=UTC)
FALLBACK_MAIN_EVENT_START = datetime(2026, 9, 4, 16, 0, 0, tzinfo=UTC)


@dataclass
class ZeventGuild:
    """What the tracker keeps for one guild: its message, markers and Discord event.

    Everything else (the edition, its data, the rendered embeds) is the same
    for every guild and lives on the extension.
    """

    guild_id: str
    message: Any = None  # the tracking message, from GuildMessages
    # ``None`` until the first total is read: the first reading is the
    # baseline, not an announcement.
    last_milestone: int | None = None
    # ``None`` until read, ``False`` once read while the reference edition's
    # record still stood, ``True`` once it fell.
    record_state: bool | None = None
    markers_loaded: bool = False
    milestone_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    record_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    # The guild's scheduled event, the plan last pushed to it (``edit()``
    # leaves the model untouched, so the diff runs against this) and the
    # cover already uploaded.
    scheduled_event: Any = None
    applied_plan: Any = None
    applied_cover_url: str | None = None
    event_recovered: bool = False
    # ``/zevent-fin`` sticks: the refresh loop must not resurrect the
    # event it closed.
    event_finished: bool = False

    @property
    def channel(self) -> Any:
        return self.message.channel if self.message is not None else None


@dataclass
class StreamerInfo:
    display_name: str
    twitch_name: str
    is_online: bool
    location: str
    donation_amount: float = 0.0
    """Euros raised, used to rank which offline streamers get a slot."""


def split_streamer_list(streamer_list: str, max_length: int = 1024) -> list[str]:
    chunks: list[str] = []
    current_chunk: list[str] = []
    current_length = 0
    for streamer in streamer_list.split(", "):
        if current_length + len(streamer) + 2 > max_length:
            chunks.append(", ".join(current_chunk))
            current_chunk = [streamer]
            current_length = len(streamer)
        else:
            current_chunk.append(streamer)
            current_length += len(streamer) + 2

    if current_chunk:
        chunks.append(", ".join(current_chunk))

    return chunks
