"""Extension Esport Tracker pour le suivi des matchs Valorant via VLR.gg.

Cette extension permet de suivre les matchs de plusieurs équipes Valorant
via l'API VLR.gg (source unique).

Configuration par serveur via le dashboard web (moduleVlrgg):
- notificationChannelId: salon pour les notifications live
- reminderMinutes: rappel avant match, en minutes (0 = désactivé)
- pastMatches / upcomingMatches: matchs passés / à venir du planning (0 à 10)
- competitionView: la compétition en cours dans le planning, en classement
  (``standings``) ou en arbre dessiné (``bracket``), l'un ou l'autre selon le
  tour du match de l'équipe (``auto``), ou rien (``off``)
- teams: liste d'équipes, chacune avec:
    - name: nom de l'équipe
    - vlrTeamId: ID VLR.gg (requis)
    - channelId: salon du planning (optionnel ; son message est retrouvé via
      ``bot_messages`` en base)
    - pin: épingler le planning

The class is assembled as a mixin composition so that each concern lives in its
own module (``api``, ``embeds``, ``notifications``, ``reminders``, ``commands``).
Shared data classes, constants, and helpers are in :mod:`._common`.
"""

from interactions import Client, Extension, listen

from features.vlrgg import BracketImage
from src.core.logging import log_failure
from src.discord_ext.channels import fetch_guild_channel

from ._common import (
    DEFAULT_REMINDER_MINUTES,
    VLRGG,
    ServerState,
    TeamConfig,
    TeamState,
    logger,
)
from .api import ApiMixin
from .commands import CommandsMixin
from .embeds import EmbedsMixin
from .notifications import NotificationsMixin
from .reminders import RemindersMixin


def _reminder_minutes(srv_config: dict) -> int:
    try:
        return max(int(srv_config.get("reminderMinutes", DEFAULT_REMINDER_MINUTES)), 0)
    except (TypeError, ValueError):
        return DEFAULT_REMINDER_MINUTES


class VlrggExtension(
    ApiMixin, EmbedsMixin, NotificationsMixin, RemindersMixin, CommandsMixin, Extension
):
    """Discord extension combining VLR.gg API, embeds, notifications, reminders and commands."""

    MODULE_KEYS = ("moduleVlrgg",)

    # Per-guild channels and team messages are fetched once, at startup.

    RELOAD_ON_SAVE = True

    def __init__(self, bot: Client):
        self.bot: Client = bot
        self._servers: dict[str, ServerState] = {}
        # La dernière image d'arbre de chaque équipe, redessinée quand l'arbre change
        self._brackets: dict[str, BracketImage] = {}

    @listen()
    async def on_startup(self) -> None:
        """Initialise les états par serveur et démarre les tâches planifiées."""
        try:
            await self._initialize_all_servers()
            if not self.schedule.running:
                self.schedule.start()
            if not self.live_update.running:
                self.live_update.start()
        except Exception as e:
            log_failure(logger, f"Erreur lors de l'initialisation: {e}")

    async def _initialize_all_servers(self) -> None:
        """Initialise les messages et canaux pour tous les serveurs activés."""
        for server_id in VLRGG.guild_ids():
            srv_config = VLRGG.get(server_id)
            teams_raw = srv_config.get("teams", [])

            if not teams_raw:
                logger.warning(f"Serveur {server_id}: aucune équipe configurée")
                continue

            server_state = ServerState(
                server_id=server_id,
                notification_channel_id=srv_config.get("notificationChannelId"),
            )

            # Charger le canal de notification du serveur
            if server_state.notification_channel_id:
                server_state.notification_channel = await fetch_guild_channel(
                    self.bot, server_id, server_state.notification_channel_id, logger=logger
                )

            # Initialiser chaque équipe
            for team_raw in teams_raw:
                team_cfg = TeamConfig.from_dict(team_raw)
                team_state = TeamState(
                    team_config=team_cfg,
                    server_id=server_id,
                    notification_channel=server_state.notification_channel,
                    reminder_minutes=_reminder_minutes(srv_config),
                )

                server_state.teams[team_cfg.name] = team_state

            self._servers[server_id] = server_state

            # Restaurer les matchs live persistés
            await self._restore_live_state(server_id, server_state)

            logger.info(
                f"Serveur {server_id}: {len(server_state.teams)} équipe(s) initialisée(s) "
                f"({', '.join(server_state.teams.keys())})"
            )


def setup(bot: Client):
    VlrggExtension(bot)
