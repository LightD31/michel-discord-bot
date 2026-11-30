"""
Backup Extension

Automatically backs up all MongoDB databases (global + per-guild) to local
JSON files once a day.  Also exposes a ``/sauvegarde`` slash command so an
admin can trigger a backup manually; it backs up every guild, so it is only
registered on the dev server (``discord.devGuildId``).

Backups are stored under ``data/backups/<timestamp>/`` and the most recent
N are kept (older ones are pruned automatically).

All parameters (directory, retention count, hour) are configurable via the
global config section ``backup`` in the Web UI.
"""

import os
from datetime import datetime

from interactions import (
    Client,
    Embed,
    Extension,
    OptionType,
    OrTrigger,
    Permissions,
    SlashContext,
    Task,
    TimeTrigger,
    listen,
    slash_command,
    slash_option,
)

from src.core import backup_format, clock
from src.core import logging as logutil
from src.core.config import global_config
from src.core.db import mongo_manager
from src.discord_ext.look import card
from src.discord_ext.scopes import guild_scopes
from src.webui.schemas import ModuleHelp, SchemaBase, register_section, ui

logger = logutil.init_logger(__name__)

# ── Defaults (overridden by config) ──────────────────────────────────
DEFAULT_BACKUP_DIR = backup_format.DEFAULT_BACKUP_DIR
DEFAULT_MAX_BACKUPS = 7
DEFAULT_BACKUP_HOUR = 4  # 04:00 local time

# With no dev guild configured ``/sauvegarde`` is registered nowhere; the daily
# backup still runs.
_DEV_GUILD = global_config().get("discord", {}).get("devGuildId")


def effective_retention(requested: int | None, configured: int) -> int:
    """How many backups a manual run keeps: the configured count, or more if asked.

    ``/sauvegarde`` may raise retention for one run but never lower it: the run
    prunes the oldest folders, so a ``max_backups:1`` would otherwise wipe the
    whole history in one command.
    """
    return configured if requested is None else max(requested, configured)


def _load_backup_config() -> dict:
    """Load the backup section from the global config."""
    section = global_config().get("backup")
    return section if isinstance(section, dict) else {}


class BackupExtension(Extension):
    """Daily MongoDB backup extension."""

    MODULE_KEYS = ()
    GLOBAL_SECTIONS = ("discord",)  # /sauvegarde is scoped to devGuildId at import
    HELP_LABEL = "💾 Sauvegardes"  # heading in /aide (dev guild only)
    HELP = ModuleHelp(
        "Les sauvegardes de la base de données du bot.",
        ("/sauvegarde",),
        "Les sauvegardes se font toutes seules, au rythme réglé dans la configuration globale.",
    )

    def __init__(self, bot: Client) -> None:
        self.bot = bot
        self._refresh_config()

    def _refresh_config(self) -> None:
        """(Re-)read settings from the global config file."""
        cfg = _load_backup_config()
        self.backup_enabled: bool = cfg.get("enabled", True)
        self.backup_dir: str = cfg.get("backupDir", DEFAULT_BACKUP_DIR)
        self.max_backups: int = int(cfg.get("maxBackups", DEFAULT_MAX_BACKUPS))
        self.backup_hour: int = int(cfg.get("backupHour", DEFAULT_BACKUP_HOUR))

    @listen()
    async def on_startup(self) -> None:
        """Start the hourly check task once the bot is ready."""
        if not self.daily_backup.running:
            self.daily_backup.start()
        if self.backup_enabled:
            logger.info(
                "Backup extension loaded – daily backup scheduled at %02d:00",
                self.backup_hour,
            )
        else:
            logger.info("Backup extension loaded – automatic backups DISABLED")

    # Run every hour; the task itself checks if it's the configured hour
    # so the backup hour can be changed at runtime via the config UI.
    @Task.create(OrTrigger(*[TimeTrigger(hour=h, utc=False) for h in range(24)]))
    async def daily_backup(self) -> None:
        """Run the daily automated backup if the current hour matches config."""
        self._refresh_config()

        if not self.backup_enabled:
            return

        if clock.local_now().hour != self.backup_hour:
            return

        logger.info("Starting scheduled daily backup…")
        try:
            path = await mongo_manager.backup_all(
                backup_dir=self.backup_dir, max_backups=self.max_backups
            )
            logger.info("Scheduled backup saved to %s", path)
        except Exception as e:
            logger.error("Scheduled backup failed: %s", e, exc_info=True)

    @slash_command(
        name="sauvegarde",
        description="Créer une sauvegarde manuelle de la base de données",
        default_member_permissions=Permissions.ADMINISTRATOR,
        scopes=guild_scopes([_DEV_GUILD]),
    )
    @slash_option(
        name="garder",
        description="Nombre de sauvegardes à conserver (jamais moins que la config)",
        opt_type=OptionType.INTEGER,
        required=False,
        min_value=1,
        max_value=30,
        argument_name="max_backups",
    )
    async def backup_command(self, ctx: SlashContext, max_backups: int | None = None) -> None:
        """Slash command to trigger a backup manually (admin only)."""
        self._refresh_config()
        effective_max = effective_retention(max_backups, self.max_backups)

        await ctx.defer()
        try:
            start = clock.now()
            path = await mongo_manager.backup_all(
                backup_dir=self.backup_dir, max_backups=effective_max
            )
            elapsed = (clock.now() - start).total_seconds()

            embed = card(
                "michel",
                "success",
                title="✅ Sauvegarde terminée",
                description=f"Sauvegarde enregistrée dans `{path}`",
            )
            embed.add_field(name="Durée", value=f"{elapsed:.1f}s", inline=True)
            embed.add_field(name="Rétention", value=f"{effective_max} sauvegardes", inline=True)
            await ctx.send(embed=embed)
        except Exception as e:
            logger.error("Manual backup failed: %s", e, exc_info=True)
            embed = card("michel", "error", title="❌ Erreur de sauvegarde", description=str(e))
            await ctx.send(embed=embed)


# ── The global « Sauvegarde BDD » section (P49).


@register_section("backup")
class BackupSection(SchemaBase):
    __label__ = "Sauvegarde BDD"
    __icon__ = "💾"

    enabled: bool = ui(
        "Activé",
        "boolean",
        default=True,
        description="Activer la sauvegarde automatique quotidienne.",
    )
    backupDir: str = ui(
        "Dossier de sauvegarde",
        "string",
        default=backup_format.DEFAULT_BACKUP_DIR,
        description="Chemin du dossier où les sauvegardes sont stockées.",
    )
    maxBackups: int = ui(
        "Nombre de sauvegardes",
        "number",
        ge=1,
        le=365,
        default=7,
        description="Nombre de sauvegardes à conserver (les plus anciennes sont supprimées).",
    )
    backupHour: int = ui(
        "Heure de sauvegarde",
        "number",
        ge=0,
        le=23,
        default=4,
        description="Heure locale à laquelle la sauvegarde quotidienne est effectuée (0-23).",
    )
