"""`/zevent-fin`: post the final recap embed once the event is over."""

import os

from interactions import (
    MessageFlags,
    Permissions,
    SlashContext,
    slash_command,
    slash_default_member_permission,
)

from src.core import logging as logutil
from src.core.http import fetch
from src.core.logging import log_failure
from src.discord_ext.look import embeds_to_v2
from src.discord_ext.messages import (
    edit_message_if_changed,
    guild_id_of,
    member_of,
    module_off,
    send_error,
    send_success,
)
from src.discord_ext.scopes import guild_scopes

from ._base import ZeventBase
from ._common import API_URL, ZEVENT, ZeventGuild

logger = logutil.init_logger(__name__)


class CommandsMixin(ZeventBase):
    """Admin command to freeze the guild's tracker message with the final recap."""

    @slash_command(
        name="zevent-fin",
        description="Publie le récapitulatif final après l'évènement",
        scopes=guild_scopes(ZEVENT.guild_ids()),
    )
    @slash_default_member_permission(Permissions.MANAGE_GUILD)
    async def end(self, ctx: SlashContext):
        # The default permission is only a default: a server can open the
        # command to everyone, and it ends the tracking and the scheduled event.
        if not member_of(ctx).has_permission(Permissions.MANAGE_GUILD):
            await ctx.send("Il faut la permission « Gérer le serveur ».", ephemeral=True)
            return
        problem = await self.publish_final_recap(guild_id_of(ctx))
        if problem:
            await send_error(ctx, problem)
        else:
            await send_success(ctx, "Récapitulatif final publié.")

    async def publish_final_recap(self, guild_id: str) -> str | None:
        """Freeze *guild_id*'s tracker with the final recap; None when done, else why not.

        Shared by ``/zevent-fin`` and the module page's « Publier le récapitulatif
        final » (P44), which reaches it through ``WebUIContext.extension_method``.
        """
        settings = ZEVENT.get(guild_id)
        if not settings:
            return module_off("Zevent")
        if not API_URL:
            return (
                "L'API Zevent n'est pas configurée : renseigne-la dans la section globale Zevent."
            )
        guild = self.guilds.setdefault(guild_id, ZeventGuild(guild_id))
        try:
            data = await fetch(API_URL, return_type="json")
            if not data or not self._validate_api_data(data, "zevent"):
                return "Les données du Zevent sont illisibles pour le moment : réessaie plus tard."

            total_amount = self._safe_get_data(
                data, ["donationAmount", "formatted"], "Données indisponibles"
            )
            streams = await self.categorize_streams(self._safe_get_data(data, ["live"], []))

            embeds = [
                self.create_main_embed(total_amount, finished=True),
                self.create_location_embed(
                    "streamers présents sur place",
                    streams["LAN"],
                    finished=True,
                    withlink=False,
                    total_count=self._get_stream_total_count(streams, "LAN"),
                ),
                self.create_location_embed(
                    "participants à distance",
                    streams["Online"],
                    finished=True,
                    withlink=False,
                    total_count=self._get_stream_total_count(streams, "Online"),
                ),
            ]

            embeds = self.ensure_embeds_fit_limit(embeds)

            # The recap freezes the tracker, so the guild's scheduled event has
            # nothing left to announce either.
            await self.sync_scheduled_event(
                guild, settings, data, None, concert_active=False, finished=True
            )

            message = await self.messages.get(guild_id, settings)
            if not message:
                return "Le message de suivi est introuvable : choisis son salon dans les réglages."
            await edit_message_if_changed(
                message,
                components=embeds_to_v2(embeds),
                flags=MessageFlags.IS_COMPONENTS_V2,
                logger=logger,
            )
            return None
        except Exception as e:
            log_failure(logger, "Could not publish the Zevent final recap of %s: %s", guild_id, e)
            return "Le récapitulatif final n'a pas pu être publié : réessaie dans un instant."
