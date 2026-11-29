"""``/suggerer`` (anyone), the staff decisions, and the card's buttons.

``/suggerer`` opens a form (a title and the idea); right-click a message →
Applications → "💡 En faire une suggestion" opens the same form holding the
message's text, and the suggestion links back to it. Each suggestion is posted
with 👍 / 👎 and the staff's ✅ Approuver / ❌ Refuser / 🛠️ Implémentée: anyone
sees them, only the staff role (or an administrator) may use them, and each asks
for an optional reason. A "Discussion #12" thread opens on the post. The author
hears of the decision by DM. ``/suggestion approuver|refuser|implementer`` does
the same from a command, its ``id`` autocompleting the open suggestions.
"""

import re
from typing import TYPE_CHECKING, Any

from interactions import (
    ActionRow,
    AutocompleteContext,
    Button,
    ButtonStyle,
    ComponentContext,
    ContextMenuContext,
    Embed,
    Modal,
    ModalContext,
    OptionType,
    ParagraphText,
    Permissions,
    ShortText,
    SlashContext,
    Timestamp,
    component_callback,
    message_context_menu,
    modal_callback,
    slash_command,
    slash_default_member_permission,
    slash_option,
)

from features.suggestions import DECISIONS_FROM, Suggestion, next_decisions
from src.core import clock
from src.core.logging import log_failure
from src.core.text import clip
from src.discord_ext.autocomplete import CHOICE_NAME_LIMIT, MAX_CHOICES
from src.discord_ext.channels import fetch_guild_channel
from src.discord_ext.look import card
from src.discord_ext.mentions import NO_PINGS
from src.discord_ext.menus import menu_help
from src.discord_ext.messages import (
    edit_message_if_changed,
    fetch_user_safe,
    guild_id_of,
    guild_of,
    jump_url,
    module_off,
    send_error,
    send_success,
)
from src.discord_ext.scopes import guild_scopes
from src.discord_ext.staff import is_staff
from src.discord_ext.suggestions import (
    DECIDE_PREFIX,
    STATUS_LABELS,
    Decider,
    build_embed,
    suggestion_components,
    take_decision,
)

from ._common import SUGGESTIONS, logger

MAX_SUGGESTION_LENGTH = 1500
MAX_TITLE_LENGTH = 100
MAX_REASON_LENGTH = 500
SUGGEST_MENU = "💡 En faire une suggestion"
NEW_FORM = "suggest_new"
SUGGEST_FORM = "suggest_from"  # suggest_from:{channel_id}:{message_id}
_SUGGEST_FORM_RE = re.compile(rf"^{SUGGEST_FORM}:(\d+):(\d+)$")
REASON_PREFIX = "suggreason"  # suggreason:{sugg_id}:{status}
_STATUSES = "|".join(DECISIONS_FROM)
_DECIDE_RE = re.compile(rf"^{DECIDE_PREFIX}:(\d+):({_STATUSES})$")
_REASON_RE = re.compile(rf"^{REASON_PREFIX}:(\d+):({_STATUSES})$")

# What the reason form asks, by decision.
REASON_TITLES = {
    "approved": "Approuver la suggestion",
    "denied": "Refuser la suggestion",
    "implemented": "Marquer comme implémentée",
}


def staff_only(staff_role: Any) -> str:
    """Who may decide, said to a member who may not."""
    if staff_role:
        return (
            f"Seuls le rôle <@&{staff_role}> et les administrateurs peuvent trancher "
            "une suggestion."
        )
    return (
        "Seuls les administrateurs peuvent trancher une suggestion (aucun rôle staff "
        "n'est choisi dans le tableau de bord)."
    )


def suggest_form(custom_id: str, text: str = "") -> Modal:
    """The form of ``/suggerer`` and of the right-click menu (then holding the message)."""
    return Modal(
        ShortText(
            label="En quelques mots",
            custom_id="title",
            placeholder="Ex. Un salon pour la musique",
            required=True,
            max_length=MAX_TITLE_LENGTH,
        ),
        ParagraphText(
            label="Ta suggestion",
            custom_id="text",
            placeholder="Explique ton idée : ce qu'elle change, pourquoi elle aiderait",
            value=text[:MAX_SUGGESTION_LENGTH] or None,
            required=True,
            max_length=MAX_SUGGESTION_LENGTH,
        ),
        title="Proposer une suggestion",
        custom_id=custom_id,
    )


def reason_form(sugg_id: int, status: str) -> Modal:
    return Modal(
        ParagraphText(
            label="Motif (facultatif)" if status != "implemented" else "Note (facultatif)",
            custom_id="reason",
            placeholder="L'auteur le reçoit en MP, et il s'affiche sur la suggestion",
            required=False,
            max_length=MAX_REASON_LENGTH,
        ),
        title=f"{REASON_TITLES[status]} #{sugg_id}",
        custom_id=f"{REASON_PREFIX}:{sugg_id}:{status}",
    )


def open_choices(suggestions: list[Suggestion], typed: str) -> list[dict[str, Any]]:
    """The staff autocomplete: "#12 · Un salon musique", matched on number or words."""
    needle = typed.strip().lower().lstrip("#")
    choices = []
    for s in suggestions:
        label = f"#{s.id} · {s.title or s.text}"
        if needle in label.lower():
            choices.append({"name": clip(label, CHOICE_NAME_LIMIT), "value": s.id})
    return choices[:MAX_CHOICES]


def _id_option(description: str = "La suggestion (choisis-la dans la liste)"):
    return slash_option(
        "id",
        description,
        opt_type=OptionType.INTEGER,
        required=True,
        min_value=1,
        autocomplete=True,
        argument_name="sugg_id",
    )


def _reason_option(description: str = "Motif, envoyé à l'auteur (facultatif)"):
    return slash_option(
        "motif",
        description,
        opt_type=OptionType.STRING,
        required=False,
        max_length=MAX_REASON_LENGTH,
        argument_name="reason",
    )


class CommandsMixin:
    """``/suggerer``, the form, the staff's buttons and ``/suggestion ...``."""

    bot: Any

    if TYPE_CHECKING:

        def repository(self, guild_id: str | int) -> Any: ...

    @slash_command(
        name="suggerer",
        description="Proposer une idée pour le serveur",
        scopes=guild_scopes(SUGGESTIONS.guild_ids()),
    )
    async def suggest(self, ctx: SlashContext) -> None:
        if not SUGGESTIONS.get(guild_id_of(ctx)):
            await send_error(ctx, module_off("suggestions"), icon="💡")
            return
        await ctx.send_modal(suggest_form(NEW_FORM))

    @modal_callback(NEW_FORM)
    async def on_new_form(self, ctx: ModalContext, title: str = "", text: str = "") -> None:
        await self.publish_suggestion(ctx, text.strip(), title=title.strip())

    @menu_help("Proposer ce message comme suggestion, à reformuler")
    @message_context_menu(name=SUGGEST_MENU, scopes=guild_scopes(SUGGESTIONS.guild_ids()))
    async def suggest_from_message(self, ctx: ContextMenuContext) -> None:
        message: Any = ctx.target
        custom_id = f"{SUGGEST_FORM}:{ctx.channel_id}:{message.id}"
        await ctx.send_modal(suggest_form(custom_id, message.content or ""))

    @modal_callback(_SUGGEST_FORM_RE)
    async def on_suggest_form(self, ctx: ModalContext, title: str = "", text: str = "") -> None:
        match = _SUGGEST_FORM_RE.match(ctx.custom_id)
        if not match:
            return
        channel_id, message_id = match.groups()
        source = jump_url(guild_id_of(ctx), channel_id, message_id)
        await self.publish_suggestion(ctx, text.strip(), title=title.strip(), source_url=source)

    async def publish_suggestion(
        self, ctx: Any, text: str, *, title: str = "", source_url: str | None = None
    ) -> None:
        """Post *text* as a suggestion in the configured channel, and open its thread."""
        settings = SUGGESTIONS.get(guild_id_of(ctx))
        if not settings:
            await send_error(ctx, module_off("suggestions"), icon="💡")
            return
        if not text:
            await send_error(ctx, "Ta suggestion est vide.")
            return
        if len(text) > MAX_SUGGESTION_LENGTH:
            await send_error(
                ctx,
                f"La suggestion est trop longue ({len(text)} caractères) : "
                f"{MAX_SUGGESTION_LENGTH} au plus.",
            )
            return

        channel_id = settings.get("suggestChannelId")
        if not channel_id:
            await send_error(
                ctx,
                "Aucun salon de suggestions n'est choisi : un administrateur peut le faire "
                "dans le tableau de bord.",
            )
            return

        channel = await fetch_guild_channel(self.bot, guild_id_of(ctx), channel_id, logger=logger)
        if channel is None or not hasattr(channel, "send"):
            await send_error(ctx, "Salon de suggestions introuvable.")
            return

        await ctx.defer(ephemeral=True)

        repo = self.repository(guild_id_of(ctx))
        sugg_id = await repo.next_id()
        suggestion = Suggestion(
            id=sugg_id,
            guild_id=guild_id_of(ctx),
            channel_id=str(channel.id),
            author_id=str(ctx.author.id),
            title=title[:MAX_TITLE_LENGTH] or None,
            text=text,
            source_url=source_url,
            created_at=clock.now(),
        )
        await repo.add(suggestion)

        anonymous = bool(settings.get("anonymous", False))
        try:
            sent = await channel.send(
                embeds=[build_embed(suggestion, anonymous=anonymous)],
                components=suggestion_components(suggestion),
            )
        except Exception as e:
            log_failure(logger, "Failed to publish suggestion %s: %s", sugg_id, e)
            await send_error(ctx, "Je n'ai pas pu publier la suggestion : réessaie.")
            return

        await repo.set_message(sugg_id, str(sent.id))
        if settings.get("discussionThreads", True):
            await self._open_thread(repo, suggestion, sent)
        logger.info(
            "Suggestion #%s created by %s in guild %s",
            sugg_id,
            ctx.author.username,
            guild_id_of(ctx),
        )
        await send_success(ctx, f"Suggestion **#{sugg_id}** publiée dans <#{channel.id}>.")

    async def _open_thread(self, repo: Any, suggestion: Suggestion, message: Any) -> None:
        """The "Discussion #12" thread on the post; the suggestion stands without it."""
        name = f"Discussion #{suggestion.id}"
        if suggestion.title:
            name += f" · {suggestion.title}"
        try:
            thread = await message.create_thread(name=clip(name, 100))
            await repo.set_thread(suggestion.id, str(thread.id))
        except Exception as e:
            logger.warning("No discussion thread for suggestion #%s: %s", suggestion.id, e)

    # ── The staff's buttons ─────────────────────────────────────────────

    @component_callback(_DECIDE_RE)
    async def on_decide_button(self, ctx: ComponentContext) -> None:
        match = _DECIDE_RE.match(ctx.custom_id)
        if not match:
            return
        settings = SUGGESTIONS.get(guild_id_of(ctx))
        if not settings:
            await send_error(ctx, module_off("suggestions"), icon="💡")
            return
        staff_role = settings.get("staffRoleId")
        if not is_staff(ctx.author, staff_role):
            await send_error(ctx, staff_only(staff_role), icon="🔒")
            return
        await ctx.send_modal(reason_form(int(match[1]), match[2]))

    @modal_callback(_REASON_RE)
    async def on_reason_form(self, ctx: ModalContext, reason: str = "") -> None:
        match = _REASON_RE.match(ctx.custom_id)
        if not match:
            return
        await self.decide(ctx, int(match[1]), match[2], reason.strip() or None)

    # ── /suggestion approuver | refuser | implementer ──────────────────

    @slash_command(
        name="suggestion",
        description="Trancher une suggestion (staff)",
        sub_cmd_name="approuver",
        sub_cmd_description="Approuver une suggestion",
        scopes=guild_scopes(SUGGESTIONS.guild_ids()),
    )
    @_id_option()
    @_reason_option()
    # Hidden from members; the staff role is checked when it runs. A staff
    # role without "Gérer les messages" gets it back in the server's
    # Intégrations settings (the schema says so).
    @slash_default_member_permission(Permissions.MANAGE_MESSAGES)
    async def suggestion_approve(
        self, ctx: SlashContext, sugg_id: int, reason: str | None = None
    ) -> None:
        await self.decide(ctx, sugg_id, "approved", reason)

    @suggestion_approve.subcommand(
        sub_cmd_name="refuser",
        sub_cmd_description="Refuser une suggestion",
    )
    @_id_option()
    @_reason_option()
    async def suggestion_deny(
        self, ctx: SlashContext, sugg_id: int, reason: str | None = None
    ) -> None:
        await self.decide(ctx, sugg_id, "denied", reason)

    @suggestion_approve.subcommand(
        sub_cmd_name="implementer",
        sub_cmd_description="Marquer une suggestion comme implémentée",
    )
    @_id_option()
    @_reason_option("Note, envoyée à l'auteur (facultatif)")
    async def suggestion_implement(
        self, ctx: SlashContext, sugg_id: int, reason: str | None = None
    ) -> None:
        await self.decide(ctx, sugg_id, "implemented", reason)

    @suggestion_implement.autocomplete("id")
    @suggestion_deny.autocomplete("id")
    @suggestion_approve.autocomplete("id")
    async def open_suggestion_choices(self, ctx: AutocompleteContext) -> None:
        """The suggestions still to decide, newest first (approved ones, to implement them)."""
        if not SUGGESTIONS.get(guild_id_of(ctx)):
            await ctx.send(choices=[])
            return
        try:
            found = await self.repository(guild_id_of(ctx)).list_in(["pending", "approved"], 100)
        except Exception as e:
            logger.warning("Could not list the open suggestions: %s", e)
            found = []
        await ctx.send(choices=open_choices(found, ctx.input_text))

    async def decide(self, ctx: Any, sugg_id: int, status: str, reason: str | None) -> None:
        """Take a staff decision, from a button's form or a command, once."""
        settings = SUGGESTIONS.get(guild_id_of(ctx))
        if not settings:
            await send_error(ctx, module_off("suggestions"), icon="💡")
            return
        staff_role = settings.get("staffRoleId")
        if not is_staff(ctx.author, staff_role):
            await send_error(ctx, staff_only(staff_role), icon="🔒")
            return
        outcome = await take_decision(
            self.bot,
            self.repository(guild_id_of(ctx)),
            guild_id=guild_id_of(ctx),
            guild_name=getattr(guild_of(ctx), "name", None) or "le serveur",
            settings=settings,
            sugg_id=sugg_id,
            status=status,
            reason=reason,
            decider=Decider(str(ctx.author.id), ctx.author.display_name),
        )
        if outcome.missing:
            await send_error(ctx, f"Suggestion #{sugg_id} introuvable.")
        elif outcome.suggestion is None:
            await send_error(
                ctx,
                f"La suggestion **#{sugg_id}** est déjà {STATUS_LABELS[outcome.current_status or status]} : "
                "rien n'a changé.",
            )
        else:
            await send_success(ctx, f"Suggestion **#{sugg_id}** {STATUS_LABELS[status]}.")
