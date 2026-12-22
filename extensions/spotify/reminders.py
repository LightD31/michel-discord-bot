"""Daily vote reminders: a DM at the member's hour while they haven't voted."""

from datetime import timedelta

from interactions import (
    Button,
    ButtonStyle,
    IntervalTrigger,
    OptionType,
    SlashContext,
    Task,
    slash_command,
    slash_option,
    spread_to_rows,
)
from interactions.api.events import Component

from src.core import clock, log_context
from src.core import logging as logutil
from src.core.logging import log_failure
from src.discord_ext.messages import (
    fetch_user_safe,
    guild_id_of,
    send_error,
)
from src.discord_ext.scopes import guild_scopes

from ._base import SpotifyBase
from ._common import (
    SERVERS,
    SPOTIFY,
    ServerData,
    active_servers,
    is_active,
)

# Discord shows at most 25 buttons on a message (5 rows of 5).
MAX_BUTTONS = 25


logger = logutil.init_logger(__name__)


class VoteRemindersMixin(SpotifyBase):
    """/musique rappel activer | retirer, and the reminders sent."""

    @slash_command(
        name="musique",
        description="La playlist du serveur",
        group_name="rappel",
        group_description="Le rappel pour voter pour la chanson du jour",
        sub_cmd_name="activer",
        sub_cmd_description="Ajoute un rappel pour voter pour la chanson du jour",
        scopes=guild_scopes(SPOTIFY.guild_ids()),
    )
    @slash_option(
        name="heure",
        description="Heure du rappel",
        opt_type=OptionType.INTEGER,
        required=True,
        min_value=0,
        max_value=23,
    )
    @slash_option(
        "minute",
        "Minute du rappel",
        OptionType.INTEGER,
        required=True,
        min_value=0,
        max_value=59,
    )
    async def setreminder(self, ctx: SlashContext, heure, minute):
        """Schedule a recurring daily DM nudging the user to vote."""
        server = self.get_server(guild_id_of(ctx))
        if not server.daily_vote:
            await send_error(
                ctx,
                "Il n'y a pas de vote quotidien sur ce serveur : un administrateur peut "
                "l'activer dans le tableau de bord (Spotify → Vote quotidien).",
                icon="🗳️",
            )
            return
        await self.ensure_state(server)
        if str(ctx.channel_id) == str(server.channel_id):
            logger.info("%s a ajouté un rappel à %s:%s", ctx.user.display_name, heure, minute)
            remind_time = clock.next_at_local(int(heure), int(minute))
            if remind_time not in server.reminders:
                server.reminders[remind_time] = set()
            server.reminders[remind_time].add(ctx.user.id)
            await self.save_reminders(server)

            await ctx.send(
                f"Rappel défini à {clock.to_local(remind_time).strftime('%H:%M')}.", ephemeral=True
            )
        else:
            await send_error(ctx, "Cette commande n'est pas disponible dans ce salon.")
            logger.info(
                "%s a essayé d'utiliser la commande /rappel dans le salon #%s (%s)",
                ctx.user.display_name,
                ctx.channel.name,
                ctx.channel_id,
            )

    @Task.create(IntervalTrigger(minutes=1))
    async def reminder_check(self):
        for server in active_servers():
            with log_context.scope(guild_id=server.guild_id):
                try:
                    await self._reminder_check_for_server(server)
                except Exception as e:
                    log_failure(
                        logger, "Error in reminder_check for server %s: %s", server.guild_id, e
                    )

    async def _reminder_check_for_server(self, server: ServerData):
        logger.debug("reminder_check lancé pour le serveur %s", server.guild_id)
        await self.ensure_state(server)
        current_time = clock.now()
        reminders_to_remove = []
        try:
            for remind_time, user_ids in server.reminders.copy().items():
                if current_time < remind_time:
                    continue
                for user_id in user_ids.copy():
                    # Rescheduled whatever the DM does: one member with closed
                    # DMs must not keep the others' reminders from going out.
                    # Without a daily vote there is nothing to remind of, but the
                    # reminder keeps its hour for when the vote is switched back on.
                    if server.daily_vote:
                        await self._send_vote_reminder(server, user_id)
                    if user_id not in user_ids:
                        continue  # removed while the message was going out
                    server.reminders.setdefault(
                        clock.local_step(remind_time, timedelta(days=1)), set()
                    ).add(user_id)
                    user_ids.remove(user_id)
                if not user_ids:
                    reminders_to_remove.append(remind_time)
        finally:
            for remind_time in reminders_to_remove:
                server.reminders.pop(remind_time, None)
            await self.save_reminders(server)

    async def forget_member_reminders(self, guild_id: str, user_id: str) -> int:
        """Drop a member's reminders from memory, for ``/mes-donnees``.

        Their documents are already deleted (and counted) by
        :class:`~features.userdata.UserDataRepository`: without this, the next
        save would write them back.
        """
        server = SERVERS.get(str(guild_id))
        if server is None or not server.loaded:
            return 0
        uid = int(user_id)
        for moment, holders in list(server.reminders.items()):
            holders.discard(uid)
            if not holders:
                server.reminders.pop(moment, None)
        if is_active(server):
            await self.save_reminders(server)
        return 0

    async def _send_vote_reminder(self, server: ServerData, user_id) -> None:
        """DM *user_id* a nudge to vote, unless they already voted today. Never raises."""
        try:
            _, user = await fetch_user_safe(self.bot, user_id)
            if not user:
                return
            vote_doc = await server.repo.get_votes_doc(str(server.vote_infos["track_id"]))
            if vote_doc and vote_doc["votes"].get(str(user_id)) is not None:
                logger.debug(
                    "%s a déjà voté aujourd'hui !, pas de rappel envoyé", user.display_name
                )
                return
            await user.send(
                f"Hey {user.mention}, tu n'as pas voté aujourd'hui :pleading_face: \n"
                f"https://discord.com/channels/{server.guild_id}/"
                f"{server.channel_id}/{server.vote_infos.get('message_id')}"
            )
            logger.debug("Rappel envoyé à %s", user.display_name)
        except Exception as e:
            logger.warning("Vote reminder for %s not sent: %s", user_id, e)

    @setreminder.subcommand(
        group_name="rappel",
        group_description="Le rappel pour voter pour la chanson du jour",
        sub_cmd_name="retirer",
        sub_cmd_description="Enlève un rappel de vote pour la chanson du jour",
    )
    async def deletereminder(self, ctx: SlashContext):
        server = self.get_server(guild_id_of(ctx))
        await self.ensure_state(server)
        user_id = ctx.user.id
        reminders_list = sorted(
            remind_time for remind_time, user_ids in server.reminders.items() if user_id in user_ids
        )
        if not reminders_list:
            await send_error(ctx, "Tu n'as aucun rappel de vote.")
            return
        # One custom_id per member and reminder: another member's click on a
        # reminder at the same time must not resolve this wait.
        by_custom_id = {
            f"spotify_vote_reminder_remove:{user_id}:{i}": remind_time
            for i, remind_time in enumerate(reminders_list[:MAX_BUTTONS])
        }
        buttons = [
            Button(
                label=clock.to_local(remind_time).strftime("%H:%M"),
                style=ButtonStyle.SECONDARY,
                custom_id=custom_id,
            )
            for custom_id, remind_time in by_custom_id.items()
        ]
        message = await ctx.send(
            "Quel rappel veux-tu supprimer ?",
            components=spread_to_rows(*buttons),
            ephemeral=True,
        )
        try:
            button_ctx: Component = await self.bot.wait_for_component(
                components=buttons,
                messages=message,
                check=lambda component: component.ctx.author.id == user_id,
                timeout=60,
            )
        except TimeoutError:
            # An ephemeral message is edited through the interaction, not the channel.
            await ctx.edit(message=message, content="Aucun rappel sélectionné.", components=[])
            return
        remind_time = by_custom_id[button_ctx.ctx.custom_id]
        holders = server.reminders.get(remind_time)
        if holders is not None:
            holders.discard(user_id)
            if not holders:
                del server.reminders[remind_time]
        await self.save_reminders(server)
        await button_ctx.ctx.edit_origin(
            content=f"Rappel à {clock.to_local(remind_time).strftime('%H:%M')} supprimé.",
            components=[],
        )
        logger.info(
            "Rappel à %s supprimé pour %s",
            clock.to_local(remind_time).strftime("%H:%M"),
            ctx.user.display_name,
        )
