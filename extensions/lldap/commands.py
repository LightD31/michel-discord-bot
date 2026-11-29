"""`/inscription` (members) and `/lldap synchroniser` (admins)."""

import asyncio
from collections.abc import Iterable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from interactions import (
    Embed,
    OptionType,
    Permissions,
    SlashContext,
    slash_command,
    slash_default_member_permission,
    slash_option,
)

from features.lldap import (
    USERNAME_MAX_LENGTH,
    SyncReport,
    describe_report,
    generate_temp_password,
    normalize_email,
    normalize_username,
    protected_group_ids,
    username_from_discord,
)
from src.core import logging as logutil
from src.discord_ext.errors import failure_reply
from src.discord_ext.look import card
from src.discord_ext.messages import guild_of, member_of, send_error
from src.discord_ext.scopes import guild_scopes
from src.integrations.lldap import LldapClient, LldapError

from ._common import (
    ALREADY_LINKED,
    BAD_DISCORD_USERNAME,
    BAD_EMAIL,
    BAD_USERNAME,
    EMAIL_TAKEN,
    LLDAP,
    NO_MAPPING,
    NOT_CONFIGURED,
    NOT_ENABLED,
    PROTECTED_ONLY,
    USERNAME_TAKEN,
    guild_role_groups,
    guild_settings,
    login_url,
    service_name,
)

logger = logutil.init_logger(__name__)


@dataclass
class Registration:
    """What a registration did: the new account's credentials, or why there is none."""

    problem: str | None = None
    user_id: str | None = None
    password: str | None = None
    login: str | None = None
    service: str | None = None


class CommandsMixin:
    """Account creation for members and the manual sync for admins.

    Both commands exist only on the guilds where the module is enabled (the
    dashboard syncs a guild's commands when the module is toggled there). The
    runtime enabled check stays as a backstop for a sync that failed.
    """

    # Set up by the extension (__init__.py).
    lldap: LldapClient
    _register_lock: asyncio.Lock

    if TYPE_CHECKING:

        async def run_sync(self, guild_ids: Iterable[str] | None = None) -> SyncReport: ...

    async def _check_guild(self, ctx: SlashContext) -> str | None:
        """The guild id, or ``None`` after telling the user why the command can't run."""
        if not LLDAP.enabled(guild_of(ctx).id):
            await send_error(ctx, NOT_ENABLED)
            return None
        return str(guild_of(ctx).id)

    @slash_command(
        name="inscription",
        description="Crée ton compte LLDAP grâce à tes rôles Discord",
        scopes=guild_scopes(LLDAP.guild_ids()),
    )
    @slash_option(
        name="email",
        description="Ton adresse e-mail",
        opt_type=OptionType.STRING,
        required=True,
        max_length=254,
    )
    @slash_option(
        name="pseudo",
        description="Nom d'utilisateur souhaité (par défaut : ton pseudo Discord)",
        opt_type=OptionType.STRING,
        required=False,
        max_length=USERNAME_MAX_LENGTH,
        argument_name="username",
    )
    async def register_command(
        self, ctx: SlashContext, email: str, username: str | None = None
    ) -> None:
        guild_id = await self._check_guild(ctx)
        if guild_id is None:
            return
        await ctx.defer(ephemeral=True)
        done = await self.register_member(guild_id, member_of(ctx), email, username)
        if done.problem:
            await send_error(ctx, done.problem)
            return
        embed = card(
            "moduleLldap",
            "success",
            title=f"Compte {done.service} créé",
            description=(
                "Voici tes identifiants. Change ce mot de passe temporaire dès ta première "
                "connexion."
            ),
        )
        embed.add_field(name="Nom d'utilisateur", value=f"`{done.user_id}`", inline=True)
        embed.add_field(name="Mot de passe temporaire", value=f"`{done.password}`", inline=True)
        # Not shortened: members should see which site they are typing their password into.
        embed.add_field(name="Connexion", value=done.login, inline=False)
        await ctx.send(embeds=[embed], ephemeral=True)

    async def register_member(
        self, guild_id: str, member: Any, email: str, username: str | None
    ) -> Registration:
        """Create *member*'s LLDAP account from their mapped roles, or say why not.

        Shared by ``/inscription`` and « Mon espace » (P45), which reaches it
        through ``WebUIContext.extension_method``: the client and the lock
        that keeps two registrations apart live here.
        """
        settings = guild_settings(guild_id)
        if not settings.configured:
            return Registration(problem=NOT_CONFIGURED)
        mapping, _invalid = guild_role_groups(guild_id)
        if not mapping:
            return Registration(problem=NO_MAPPING)
        groups = sorted({group for role, group in mapping.items() if member.has_role(role)})
        if not groups:
            roles = ", ".join(f"<@&{role}>" for role in mapping)
            return Registration(
                problem=f"Il faut l'un de ces rôles pour créer un compte : {roles}."
            )
        address = normalize_email(email)
        if address is None:
            return Registration(problem=BAD_EMAIL)
        if username:
            user_id = normalize_username(username)
            if user_id is None:
                return Registration(problem=BAD_USERNAME)
        else:
            user_id = username_from_discord(member.username)
            if user_id is None:
                return Registration(problem=BAD_DISCORD_USERNAME)

        discord_id = str(member.id)
        password = generate_temp_password()
        async with self._register_lock:
            try:
                if await self.lldap.find_user_ids(settings, settings.discord_attribute, discord_id):
                    return Registration(problem=ALREADY_LINKED)
                # Never into LLDAP's built-in admin groups, whatever the mapping says.
                protected = protected_group_ids(await self.lldap.list_groups(settings))
                if protected & set(groups):
                    logger.warning(
                        "Guild %s: built-in LLDAP groups %s mapped to roles, skipped for %s",
                        guild_id,
                        sorted(protected & set(groups)),
                        discord_id,
                    )
                    groups = [group for group in groups if group not in protected]
                if not groups:
                    return Registration(problem=PROTECTED_ONLY)
                if await self.lldap.find_user_ids(settings, "email", address):
                    return Registration(problem=EMAIL_TAKEN)
                await self.lldap.create_user(
                    settings,
                    user_id=user_id,
                    email=address,
                    display_name=member.display_name,
                    discord_id=discord_id,
                )
            except LldapError as e:
                if e.conflict:
                    return Registration(problem=USERNAME_TAKEN)
                return Registration(
                    problem=failure_reply("Impossible de créer le compte", e, logger)
                )
            try:
                await self.lldap.set_password(settings, user_id, password)
                for group_id in groups:
                    await self.lldap.add_to_group(settings, user_id, group_id)
            except LldapError as e:
                logger.error(
                    "Guild %s: LLDAP setup of %s failed, rolling back: %s", guild_id, user_id, e
                )
                try:
                    await self.lldap.delete_user(settings, user_id)
                except LldapError as rollback_error:
                    logger.error(
                        "Guild %s: could not delete half-created LLDAP user %s: %s",
                        guild_id,
                        user_id,
                        rollback_error,
                    )
                return Registration(
                    problem=failure_reply("Impossible de finaliser le compte", e, logger)
                )

        logger.info(
            "Guild %s: created LLDAP user %s for %s (%s), groups %s",
            guild_id,
            user_id,
            member.username,
            discord_id,
            groups,
        )
        return Registration(
            user_id=user_id,
            password=password,
            login=login_url(guild_id, settings),
            service=service_name(guild_id),
        )

    async def linked_accounts(self, guild_id: str) -> list[dict[str, Any]]:
        """The LLDAP accounts linked to a Discord id, with their groups' names (P45).

        For the module page; raises ``LldapError`` when the server can't be read.
        """
        settings = guild_settings(guild_id)
        if not settings.configured:
            return []
        users = await self.lldap.list_users(settings)
        names = await self.lldap.list_groups(settings)
        return [
            {
                "user_id": user.user_id,
                "discord_id": user.discord_id,
                "groups": sorted(names.get(group, str(group)) for group in user.groups),
            }
            for user in users
            if user.discord_id
        ]

    @slash_command(
        name="lldap",
        description="Les commandes d'administration LLDAP",
        scopes=guild_scopes(LLDAP.guild_ids()),
    )
    @slash_default_member_permission(Permissions.ADMINISTRATOR)
    async def lldap_command(self, ctx: SlashContext) -> None:
        pass

    @lldap_command.subcommand(
        sub_cmd_name="synchroniser",
        sub_cmd_description="Synchronise maintenant les groupes LLDAP avec les rôles Discord",
    )
    async def lldap_sync(self, ctx: SlashContext) -> None:
        guild_id = await self._check_guild(ctx)
        if guild_id is None:
            return
        if not guild_settings(guild_id).configured:
            await send_error(ctx, NOT_CONFIGURED)
            return
        await ctx.defer(ephemeral=True)
        report = await self.run_sync([guild_id])
        logger.info(
            "Guild %s: manual LLDAP sync by %s (%s)", guild_id, ctx.author.username, ctx.author.id
        )
        await ctx.send(describe_report(report), ephemeral=True)
