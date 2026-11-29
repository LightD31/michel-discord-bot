"""Slash commands for member moderation + infraction history (CommandsMixin).

Member actions: ``/avertir``, ``/exclure``, ``/lever-exclusion``, ``/expulser``, ``/bannir``,
``/debannir``. History: ``/infraction liste|view|remove``. Every action records a
numbered :class:`Infraction` case, optionally DMs the target, and mirrors an
embed to the configured modlog channel.
"""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

from interactions import (
    AutocompleteContext,
    Embed,
    Member,
    OptionType,
    Permissions,
    SlashContext,
    slash_command,
    slash_default_member_permission,
    slash_option,
)

from features.moderation import (
    Infraction,
    InfractionType,
    ModerationRepository,
    clamp_timeout,
    humanize_duration,
)
from src.core import clock
from src.core.logging import log_failure
from src.core.text import format_discord_timestamp, parse_duration
from src.discord_ext.autocomplete import MAX_CHOICES, matching_choices
from src.discord_ext.errors import failure_reply
from src.discord_ext.look import card
from src.discord_ext.messages import (
    guild_id_of,
    guild_of,
    module_off,
    permission_names,
    send_error,
    send_success,
)
from src.discord_ext.scopes import guild_scopes

from ._common import (
    AUTOMOD_MODERATOR_ID,
    MODERATION,
    TYPE_LABELS,
    can_moderate,
    logger,
)
from .logging_ import build_case_embed

# Discord's cap on an audit-log reason: a longer one makes the action fail.
MAX_REASON_LENGTH = 512


async def _member(guild: Any, user_id: str) -> Any:
    """*user_id*'s member in *guild*, from the cache or Discord; None when they aren't one."""
    if guild is None or not str(user_id).isdigit():
        return None
    try:
        return guild.get_member(int(user_id)) or await guild.fetch_member(int(user_id))
    except Exception as e:
        logger.info("Member %s of %s unreadable: %s", user_id, getattr(guild, "id", "?"), e)
        return None


class ActionRefused(Exception):
    """Discord refused a sanction (permissions, hierarchy, the member left): *cause* says why."""

    def __init__(self, cause: Exception) -> None:
        super().__init__(str(cause))
        self.cause = cause


# What each sanction takes in Discord, read live on the dashboard's moderator (P46).
SANCTION_PERMISSIONS: dict[str, Permissions] = {
    "warn": Permissions.MODERATE_MEMBERS,
    "timeout": Permissions.MODERATE_MEMBERS,
    "untimeout": Permissions.MODERATE_MEMBERS,
    "kick": Permissions.KICK_MEMBERS,
    "ban": Permissions.BAN_MEMBERS,
    "unban": Permissions.BAN_MEMBERS,
}
# What a refused action said in its command, by action.
_REFUSED = {
    "timeout": "Impossible d'exclure ce membre",
    "untimeout": "Impossible de lever l'exclusion",
    "kick": "Impossible d'expulser ce membre",
    "ban": "Impossible de bannir ce membre",
    "unban": "Impossible de débannir cet utilisateur",
}


@dataclass
class Sanction:
    """What :meth:`CommandsMixin.sanction` did: the case, or why not (with its HTTP status)."""

    case: int | None = None
    problem: str | None = None
    status: int = 200


class CommandsMixin:
    """Member-moderation commands and infraction-history sub-commands."""

    bot: Any  # set by the extension (__init__.py)

    if TYPE_CHECKING:
        # __init__.py and logging_.py
        def repository(self, guild_id: str | int) -> ModerationRepository: ...

        async def log_case(
            self,
            settings: dict,
            infraction: Infraction,
            *,
            target_name: str | None = None,
            moderator_name: str | None = None,
        ) -> None: ...

        async def dm_target(self, settings: dict, target: Any, text: str) -> None: ...

    # --- shared helpers ----------------------------------------------------

    async def _guild_settings_or_error(self, ctx: SlashContext) -> dict | None:
        settings = MODERATION.get(guild_id_of(ctx))
        if not settings:
            await send_error(ctx, module_off("modération"), icon="🛡️")
            return None
        return settings

    async def _record(
        self,
        ctx: Any,
        *,
        mtype: InfractionType,
        target_id: str | int,
        reason: str | None,
        duration_seconds: int | None = None,
        expires_at: datetime | None = None,
    ) -> Infraction:
        repo = self.repository(guild_id_of(ctx))
        case_id = await repo.next_case_id()
        infraction = Infraction(
            id=case_id,
            guild_id=guild_id_of(ctx),
            user_id=str(target_id),
            moderator_id=str(ctx.author.id),
            type=mtype,
            reason=reason,
            duration_seconds=duration_seconds,
            expires_at=expires_at,
            created_at=clock.now(),
        )
        await repo.add(infraction)
        return infraction

    async def sanction(
        self,
        guild_id: str,
        actor_id: str,
        action: str,
        target_id: str,
        *,
        reason: str | None = None,
        seconds: int | None = None,
        delete_days: int = 0,
    ) -> Sanction:
        """A sanction from the dashboard (P46), with the commands' own rules and helpers.

        The moderator acts as their live member: the permission the command
        asks for (:data:`SANCTION_PERMISSIONS`) and :func:`can_moderate` are
        checked as in Discord, then the same helper records the case, DMs the
        member and logs to the modlog. Reached through
        ``WebUIContext.extension_method``.
        """
        settings = MODERATION.get(guild_id)
        if not settings:
            return Sanction(problem=module_off("modération"), status=409)
        guild = self.bot.get_guild(int(guild_id))
        actor = await _member(guild, actor_id)
        if guild is None or actor is None:
            return Sanction(problem="Tu n'es pas membre de ce serveur.", status=403)
        needed = SANCTION_PERMISSIONS[action]
        if not actor.has_permission(needed):
            return Sanction(
                problem=f"Il te faut la permission « {permission_names(needed)} », comme dans Discord.",
                status=403,
            )
        # What the helpers read from a command: the guild and who acts.
        acting = SimpleNamespace(guild=guild, guild_id=int(guild_id), author=actor)
        try:
            if action == "unban":
                infraction = await self.unban_user(acting, settings, target_id, reason)
                return Sanction(case=infraction.id)
            target = await _member(guild, target_id)
            if target is None:
                return Sanction(problem="Ce membre n'est plus sur le serveur.", status=404)
            guard = can_moderate(actor, target, getattr(guild, "me", None))
            if guard:
                return Sanction(problem=guard, status=403)
            if action == "warn":
                infraction, _ = await self.warn_member(acting, settings, target, reason)
            elif action == "timeout":
                infraction = await self.timeout_member(
                    acting, settings, target, clamp_timeout(seconds or 0), reason
                )
            elif action == "untimeout":
                infraction = await self.untimeout_member(acting, settings, target, reason)
            elif action == "kick":
                infraction = await self.kick_member(acting, settings, target, reason)
            else:
                infraction = await self.ban_member(acting, settings, target, reason, delete_days)
        except ActionRefused as e:
            return Sanction(problem=failure_reply(_REFUSED[action], e.cause, logger), status=409)
        logger.info(
            "Guild %s: %s of %s by %s from the dashboard (case #%s)",
            guild_id,
            action,
            target_id,
            actor_id,
            infraction.id,
        )
        return Sanction(case=infraction.id)

    @staticmethod
    def _reason_suffix(reason: str | None) -> str:
        return f"\nRaison : {reason}" if reason else ""

    # --- /avertir -------------------------------------------------------------

    @slash_command(
        name="avertir",
        description="Avertir un membre",
        scopes=guild_scopes(MODERATION.guild_ids()),
    )
    @slash_option(
        "membre",
        "Membre à avertir",
        opt_type=OptionType.USER,
        required=True,
        argument_name="member",
    )
    @slash_option(
        "raison",
        "Raison de l'avertissement",
        opt_type=OptionType.STRING,
        required=False,
        max_length=MAX_REASON_LENGTH,
        argument_name="reason",
    )
    @slash_default_member_permission(Permissions.MODERATE_MEMBERS)
    async def warn(self, ctx: SlashContext, member: Member, reason: str | None = None) -> None:
        settings = await self._guild_settings_or_error(ctx)
        if settings is None:
            return
        guard = can_moderate(ctx.author, member, getattr(guild_of(ctx), "me", None))
        if guard:
            await send_error(ctx, guard)
            return
        await ctx.defer(ephemeral=True)
        infraction, count = await self.warn_member(ctx, settings, member, reason)
        await send_success(
            ctx,
            f"{member.mention} averti (cas **#{infraction.id}**). "
            f"Avertissements actifs : **{count}**.",
        )

    async def warn_member(
        self, ctx: Any, settings: dict, member: Any, reason: str | None
    ) -> tuple[Infraction, int]:
        """Record a warning, DM the member and log the case: ``(case, active warnings)``.

        Shared by ``/avertir``, the "⚠️ Avertir…" right-click and a report's card;
        the caller has checked :func:`can_moderate`.
        """
        infraction = await self._record(ctx, mtype="warn", target_id=member.id, reason=reason)
        count = await self.repository(guild_id_of(ctx)).count_active_warnings(str(member.id))
        await self.dm_target(
            settings,
            member,
            f"⚠️ Tu as reçu un avertissement sur **{guild_of(ctx).name}**."
            + self._reason_suffix(reason),
        )
        await self.log_case(
            settings, infraction, target_name=member.mention, moderator_name=ctx.author.mention
        )
        return infraction, count

    # --- /exclure ----------------------------------------------------------

    @slash_command(
        name="exclure",
        description="Exclure temporairement un membre (timeout)",
        scopes=guild_scopes(MODERATION.guild_ids()),
    )
    @slash_option(
        "membre",
        "Membre à exclure",
        opt_type=OptionType.USER,
        required=True,
        argument_name="member",
    )
    @slash_option(
        "duree",
        "Durée (ex: 10m, 1h30m, 2d — max 28 j)",
        opt_type=OptionType.STRING,
        required=True,
        argument_name="duration",
    )
    @slash_option(
        "raison",
        "Raison",
        opt_type=OptionType.STRING,
        required=False,
        max_length=MAX_REASON_LENGTH,
        argument_name="reason",
    )
    @slash_default_member_permission(Permissions.MODERATE_MEMBERS)
    async def timeout(
        self, ctx: SlashContext, member: Member, duration: str, reason: str | None = None
    ) -> None:
        settings = await self._guild_settings_or_error(ctx)
        if settings is None:
            return
        guard = can_moderate(ctx.author, member, getattr(guild_of(ctx), "me", None))
        if guard:
            await send_error(ctx, guard)
            return
        secs = parse_duration(duration)
        if not secs:
            await send_error(
                ctx,
                f"Je n'ai pas compris la durée « {duration} ». Exemples : `10m`, `1h30m`, `2d`.",
                icon="⏱️",
            )
            return
        secs = clamp_timeout(secs)
        await ctx.defer(ephemeral=True)
        try:
            infraction = await self.timeout_member(ctx, settings, member, secs, reason)
        except ActionRefused as e:
            await send_error(ctx, failure_reply("Impossible d'exclure ce membre", e.cause, logger))
            return
        await send_success(
            ctx,
            f"{member.mention} exclu pour **{humanize_duration(secs)}** (cas **#{infraction.id}**).",
        )

    async def timeout_member(
        self, ctx: Any, settings: dict, member: Any, secs: int, reason: str | None
    ) -> Infraction:
        """Time the member out for *secs*, record the case, DM them and log it.

        Raises :class:`ActionRefused` when Discord refused the timeout itself
        (nothing is recorded then). Shared by ``/exclure`` and a report's card.
        """
        until = datetime.now(UTC) + timedelta(seconds=secs)
        try:
            await member.timeout(
                communication_disabled_until=until,
                reason=reason or f"Timeout par {ctx.author.username}",
            )
        except Exception as e:
            raise ActionRefused(e) from e
        infraction = await self._record(
            ctx,
            mtype="timeout",
            target_id=member.id,
            reason=reason,
            duration_seconds=secs,
            expires_at=clock.now() + timedelta(seconds=secs),
        )
        await self.dm_target(
            settings,
            member,
            f"🔇 Tu as été exclu temporairement sur **{guild_of(ctx).name}** pour "
            f"**{humanize_duration(secs)}**." + self._reason_suffix(reason),
        )
        await self.log_case(
            settings, infraction, target_name=member.mention, moderator_name=ctx.author.mention
        )
        return infraction

    # --- /lever-exclusion --------------------------------------------------------

    @slash_command(
        name="lever-exclusion",
        description="Lever l'exclusion temporaire d'un membre",
        scopes=guild_scopes(MODERATION.guild_ids()),
    )
    @slash_option(
        "membre", "Membre concerné", opt_type=OptionType.USER, required=True, argument_name="member"
    )
    @slash_option(
        "raison",
        "Raison",
        opt_type=OptionType.STRING,
        required=False,
        max_length=MAX_REASON_LENGTH,
        argument_name="reason",
    )
    @slash_default_member_permission(Permissions.MODERATE_MEMBERS)
    async def untimeout(self, ctx: SlashContext, member: Member, reason: str | None = None) -> None:
        settings = await self._guild_settings_or_error(ctx)
        if settings is None:
            return
        # Lifting a timeout follows the same hierarchy as setting one: a
        # moderator can't undo a sanction on a member who outranks them.
        guard = can_moderate(ctx.author, member, getattr(guild_of(ctx), "me", None))
        if guard:
            await send_error(ctx, guard)
            return
        await ctx.defer(ephemeral=True)
        try:
            infraction = await self.untimeout_member(ctx, settings, member, reason)
        except ActionRefused as e:
            await send_error(ctx, failure_reply("Impossible de lever l'exclusion", e.cause, logger))
            return
        await send_success(ctx, f"Exclusion de {member.mention} levée (cas **#{infraction.id}**).")

    async def untimeout_member(
        self, ctx: Any, settings: dict, member: Any, reason: str | None
    ) -> Infraction:
        """Lift the member's timeout, record and log it; :class:`ActionRefused` if Discord refuses."""
        try:
            await member.timeout(
                communication_disabled_until=None,
                reason=reason or f"Fin d'exclusion par {ctx.author.username}",
            )
        except Exception as e:
            raise ActionRefused(e) from e
        infraction = await self._record(ctx, mtype="untimeout", target_id=member.id, reason=reason)
        await self.log_case(
            settings, infraction, target_name=member.mention, moderator_name=ctx.author.mention
        )
        return infraction

    # --- /expulser -------------------------------------------------------------

    @slash_command(
        name="expulser",
        description="Expulser un membre",
        scopes=guild_scopes(MODERATION.guild_ids()),
    )
    @slash_option(
        "membre",
        "Membre à expulser",
        opt_type=OptionType.USER,
        required=True,
        argument_name="member",
    )
    @slash_option(
        "raison",
        "Raison",
        opt_type=OptionType.STRING,
        required=False,
        max_length=MAX_REASON_LENGTH,
        argument_name="reason",
    )
    @slash_default_member_permission(Permissions.KICK_MEMBERS)
    async def kick(self, ctx: SlashContext, member: Member, reason: str | None = None) -> None:
        settings = await self._guild_settings_or_error(ctx)
        if settings is None:
            return
        guard = can_moderate(ctx.author, member, getattr(guild_of(ctx), "me", None))
        if guard:
            await send_error(ctx, guard)
            return
        await ctx.defer(ephemeral=True)
        try:
            infraction = await self.kick_member(ctx, settings, member, reason)
        except ActionRefused as e:
            await send_error(ctx, failure_reply("Impossible d'expulser ce membre", e.cause, logger))
            return
        await send_success(ctx, f"{member.mention} expulsé (cas **#{infraction.id}**).")

    async def kick_member(
        self, ctx: Any, settings: dict, member: Any, reason: str | None
    ) -> Infraction:
        """DM, kick, record and log; :class:`ActionRefused` (DM corrected) if Discord refuses."""
        await self.dm_target(
            settings,
            member,
            f"👢 Tu as été expulsé de **{guild_of(ctx).name}**." + self._reason_suffix(reason),
        )
        try:
            await guild_of(ctx).kick(member, reason=reason or f"Kick par {ctx.author.username}")
        except Exception as e:
            # The DM went first (afterwards the bot may share no server with
            # them): correct it.
            await self.dm_target(
                settings,
                member,
                f"Finalement, tu n'as pas été expulsé de **{guild_of(ctx).name}**.",
            )
            raise ActionRefused(e) from e
        infraction = await self._record(ctx, mtype="kick", target_id=member.id, reason=reason)
        await self.log_case(
            settings, infraction, target_name=member.mention, moderator_name=ctx.author.mention
        )
        return infraction

    # --- /bannir --------------------------------------------------------------

    @slash_command(
        name="bannir",
        description="Bannir un membre",
        scopes=guild_scopes(MODERATION.guild_ids()),
    )
    @slash_option(
        "membre", "Membre à bannir", opt_type=OptionType.USER, required=True, argument_name="member"
    )
    @slash_option(
        "raison",
        "Raison",
        opt_type=OptionType.STRING,
        required=False,
        max_length=MAX_REASON_LENGTH,
        argument_name="reason",
    )
    @slash_option(
        "jours-messages",
        "Jours de messages à supprimer (0-7)",
        opt_type=OptionType.INTEGER,
        required=False,
        min_value=0,
        max_value=7,
        argument_name="delete_days",
    )
    @slash_default_member_permission(Permissions.BAN_MEMBERS)
    async def ban(
        self,
        ctx: SlashContext,
        member: Member,
        reason: str | None = None,
        delete_days: int = 0,
    ) -> None:
        settings = await self._guild_settings_or_error(ctx)
        if settings is None:
            return
        guard = can_moderate(ctx.author, member, getattr(guild_of(ctx), "me", None))
        if guard:
            await send_error(ctx, guard)
            return
        await ctx.defer(ephemeral=True)
        try:
            infraction = await self.ban_member(ctx, settings, member, reason, delete_days)
        except ActionRefused as e:
            await send_error(ctx, failure_reply("Impossible de bannir ce membre", e.cause, logger))
            return
        await send_success(ctx, f"{member.mention} banni (cas **#{infraction.id}**).")

    async def ban_member(
        self, ctx: Any, settings: dict, member: Any, reason: str | None, delete_days: int = 0
    ) -> Infraction:
        """DM, ban, record and log; :class:`ActionRefused` (DM corrected) if Discord refuses."""
        await self.dm_target(
            settings,
            member,
            f"🔨 Tu as été banni de **{guild_of(ctx).name}**." + self._reason_suffix(reason),
        )
        try:
            await guild_of(ctx).ban(
                member,
                # Not the deprecated delete_message_days: the library turns it
                # into days * 3600 seconds, so "7 days" deleted 7 hours.
                delete_message_seconds=delete_days * 86400,
                reason=reason or f"Ban par {ctx.author.username}",
            )
        except Exception as e:
            # The DM went first (afterwards the bot may share no server with
            # them): correct it.
            await self.dm_target(
                settings, member, f"Finalement, tu n'as pas été banni de **{guild_of(ctx).name}**."
            )
            raise ActionRefused(e) from e
        infraction = await self._record(ctx, mtype="ban", target_id=member.id, reason=reason)
        await self.log_case(
            settings, infraction, target_name=member.mention, moderator_name=ctx.author.mention
        )
        return infraction

    # --- /debannir ------------------------------------------------------------

    @slash_command(
        name="debannir",
        description="Révoquer le bannissement d'un utilisateur",
        scopes=guild_scopes(MODERATION.guild_ids()),
    )
    @slash_option(
        "utilisateur",
        "L'utilisateur banni (choisis-le dans la liste)",
        opt_type=OptionType.STRING,
        required=True,
        autocomplete=True,
        argument_name="user_id",
    )
    @slash_option(
        "raison",
        "Raison",
        opt_type=OptionType.STRING,
        required=False,
        max_length=MAX_REASON_LENGTH,
        argument_name="reason",
    )
    @slash_default_member_permission(Permissions.BAN_MEMBERS)
    async def unban(self, ctx: SlashContext, user_id: str, reason: str | None = None) -> None:
        settings = await self._guild_settings_or_error(ctx)
        if settings is None:
            return
        if not user_id.isdigit():
            await send_error(ctx, "L'ID utilisateur doit être numérique.")
            return
        await ctx.defer(ephemeral=True)
        try:
            infraction = await self.unban_user(ctx, settings, user_id, reason)
        except ActionRefused as e:
            await send_error(
                ctx, failure_reply("Impossible de débannir cet utilisateur", e.cause, logger)
            )
            return
        await send_success(ctx, f"<@{user_id}> débanni (cas **#{infraction.id}**).")

    async def unban_user(
        self, ctx: Any, settings: dict, user_id: str, reason: str | None
    ) -> Infraction:
        """Unban, record and log; :class:`ActionRefused` if Discord refuses."""
        try:
            await guild_of(ctx).unban(
                int(user_id), reason=reason or f"Unban par {ctx.author.username}"
            )
        except Exception as e:
            raise ActionRefused(e) from e
        infraction = await self._record(ctx, mtype="unban", target_id=user_id, reason=reason)
        await self.log_case(
            settings, infraction, target_name=f"<@{user_id}>", moderator_name=ctx.author.mention
        )
        return infraction

    # --- /infraction liste|view|remove -------------------------------------

    def _build_history_embed(self, member: Member, items: list[Infraction]) -> Embed:
        active = sum(1 for i in items if i.active)
        older = len(items) - 15
        embed = card(
            "moduleModeration",
            title=f"Historique de {member.display_name}",
            description=f"{len(items)} sanction(s) · {active} active(s)",
            footer=f"+{older} sanction(s) plus ancienne(s)" if older > 0 else None,
        )
        for inf in items[:15]:
            ts = format_discord_timestamp(inf.created_at, "d")
            dur = f" · {humanize_duration(inf.duration_seconds)}" if inf.duration_seconds else ""
            status = "" if inf.active else " · ❌ révoqué"
            by = (
                "🛡️ Automod"
                if inf.moderator_id == AUTOMOD_MODERATOR_ID
                else f"<@{inf.moderator_id}>"
            )
            embed.add_field(
                name=f"#{inf.id} · {TYPE_LABELS.get(inf.type, inf.type)}{dur}{status}",
                value=f"{(inf.reason or '*Aucune raison*')[:300]}\nPar {by} · {ts}",
                inline=False,
            )
        return embed

    @slash_command(
        name="infraction",
        description="Consulter et gérer l'historique de modération",
        sub_cmd_name="liste",
        sub_cmd_description="Lister les sanctions d'un membre",
        scopes=guild_scopes(MODERATION.guild_ids()),
    )
    @slash_option(
        "membre", "Membre concerné", opt_type=OptionType.USER, required=True, argument_name="member"
    )
    @slash_default_member_permission(Permissions.MODERATE_MEMBERS)
    async def infraction_list(self, ctx: SlashContext, member: Member) -> None:
        settings = await self._guild_settings_or_error(ctx)
        if settings is None:
            return
        await ctx.defer(ephemeral=True)
        items = await self.repository(guild_id_of(ctx)).list_for_user(str(member.id))
        if not items:
            await send_success(ctx, f"Aucune sanction enregistrée pour {member.mention}.")
            return
        await ctx.send(embeds=[self._build_history_embed(member, items)], ephemeral=True)

    @infraction_list.subcommand(
        sub_cmd_name="voir", sub_cmd_description="Afficher une sanction précise"
    )
    @slash_option(
        "cas",
        "Le cas (choisis-le dans la liste, ou tape son numéro)",
        opt_type=OptionType.INTEGER,
        required=True,
        min_value=1,
        autocomplete=True,
        argument_name="case_id",
    )
    async def infraction_view(self, ctx: SlashContext, case_id: int) -> None:
        settings = await self._guild_settings_or_error(ctx)
        if settings is None:
            return
        infraction = await self.repository(guild_id_of(ctx)).get(case_id)
        if not infraction:
            await send_error(ctx, f"Cas #{case_id} introuvable.")
            return
        await ctx.send(embeds=[build_case_embed(infraction)], ephemeral=True)

    @infraction_list.subcommand(
        sub_cmd_name="retirer", sub_cmd_description="Révoquer une sanction de l'historique"
    )
    @slash_option(
        "cas",
        "Le cas (choisis-le dans la liste, ou tape son numéro)",
        opt_type=OptionType.INTEGER,
        required=True,
        min_value=1,
        autocomplete=True,
        argument_name="case_id",
    )
    @slash_option(
        "raison",
        "Raison de la révocation",
        opt_type=OptionType.STRING,
        required=False,
        max_length=MAX_REASON_LENGTH,
        argument_name="reason",
    )
    async def infraction_remove(
        self, ctx: SlashContext, case_id: int, reason: str | None = None
    ) -> None:
        settings = await self._guild_settings_or_error(ctx)
        if settings is None:
            return
        repo = self.repository(guild_id_of(ctx))
        infraction = await repo.get(case_id)
        if not infraction:
            await send_error(ctx, f"Cas #{case_id} introuvable.")
            return
        if not infraction.active:
            await send_error(ctx, f"Le cas #{case_id} est déjà révoqué.")
            return
        await repo.set_active(case_id, False)
        infraction.active = False
        infraction.reason = reason or infraction.reason
        await self.log_case(settings, infraction, moderator_name=ctx.author.mention)
        await send_success(ctx, f"Cas **#{case_id}** révoqué.")

    # --- Autocompletes (P43): no id is typed by hand ----------------------------

    @unban.autocomplete("utilisateur")
    async def banned_choices(self, ctx: AutocompleteContext) -> None:
        """The server's bans by name; the value is the user's id."""
        if not MODERATION.enabled(guild_id_of(ctx)):
            await ctx.send(choices=[])
            return
        try:
            bans = await guild_of(ctx).fetch_bans()
        except Exception as e:
            # The bot may lack BAN_MEMBERS: no suggestions, the id can still be pasted.
            log_failure(logger, "Could not list the bans of %s: %s", guild_id_of(ctx), e)
            await ctx.send(choices=[])
            return
        items = [
            (f"{ban.user.username} ({ban.user.id})", str(ban.user.id))
            for ban in bans
            if getattr(ban, "user", None) is not None
        ]
        await ctx.send(choices=matching_choices(items, ctx.input_text))

    @infraction_view.autocomplete("cas")
    async def case_choices(self, ctx: AutocompleteContext) -> None:
        """Every case, newest first, by number, type and member."""
        await self._send_case_choices(ctx, active=None)

    @infraction_remove.autocomplete("cas")
    async def active_case_choices(self, ctx: AutocompleteContext) -> None:
        """The cases still active, the only ones « retirer » takes."""
        await self._send_case_choices(ctx, active=True)

    async def _send_case_choices(self, ctx: AutocompleteContext, *, active: bool | None) -> None:
        if not MODERATION.enabled(guild_id_of(ctx)):
            await ctx.send(choices=[])
            return
        guild = guild_of(ctx)
        cases = await self.repository(guild_id_of(ctx)).list(active=active, limit=200)
        items = []
        for case in cases:
            member = guild.get_member(int(case.user_id)) if case.user_id.isdigit() else None
            who = member.display_name if member is not None else case.user_id
            label = TYPE_LABELS.get(case.type, case.type)
            items.append(
                (
                    f"#{case.id} · {label} · {who} · {clock.to_local(case.created_at):%d/%m/%Y}",
                    str(case.id),
                )
            )
        # An integer option: Discord wants the numbers back as numbers.
        choices = matching_choices(items, str(ctx.input_text or ""))[:MAX_CHOICES]
        await ctx.send(choices=[{"name": c["name"], "value": int(c["value"])} for c in choices])
