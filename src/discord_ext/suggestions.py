"""A suggestion's card and the staff's decision, shared with the dashboard (P44).

The card's buttons, the reason form and ``/suggestion approuver | refuser |
implementer`` in Discord, and the module page's « Suggestions » board, all
decide through :func:`take_decision`: one conditional update
(``SuggestionsRepository.decide``, filtered on ``DECISIONS_FROM``), then the
card redrawn, a line in its « Discussion » thread and a DM to its author.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from interactions import ActionRow, Button, ButtonStyle, Embed, Timestamp

from features.suggestions import DECISIONS_FROM, Suggestion, next_decisions
from src.core import logging as logutil
from src.discord_ext.channels import fetch_guild_channel
from src.discord_ext.look import Kind, card
from src.discord_ext.mentions import NO_PINGS
from src.discord_ext.messages import edit_message_if_changed, fetch_user_safe, jump_url

logger = logutil.init_logger(__name__)

# Persistent button namespaces: suggvote:{id}:{up|down}, suggdecide:{id}:{status}.
VOTE_PREFIX = "suggvote"
DECIDE_PREFIX = "suggdecide"

# The kind of card a suggestion shows as, by status (its colour, src/discord_ext/look.py).
STATUS_KINDS: dict[str, Kind] = {
    "pending": "info",
    "approved": "success",
    "denied": "error",
    "implemented": "success",
}

STATUS_LABELS: dict[str, str] = {
    "pending": "🟦 En attente",
    "approved": "✅ Approuvée",
    "denied": "❌ Refusée",
    "implemented": "🚀 Implémentée",
}

# The staff's buttons, by the decision they take.
DECISION_BUTTONS: dict[str, tuple[str, str]] = {
    "approved": ("Approuver", "✅"),
    "denied": ("Refuser", "❌"),
    "implemented": ("Implémentée", "🛠️"),
}
# A decision that closes the discussion: its thread is archived.
FINAL = ("denied", "implemented")


def build_embed(suggestion: Suggestion, *, anonymous: bool) -> Embed:
    up, down = suggestion.tally()
    author_value = "Anonyme" if anonymous else f"<@{suggestion.author_id}>"
    title = f"Suggestion #{suggestion.id}"
    if suggestion.title:
        title += f" · {suggestion.title}"

    embed = card(
        "moduleSuggestions",
        STATUS_KINDS.get(suggestion.status, "info"),
        title=title,
        description=suggestion.text,
    )
    embed.add_field(name="Statut", value=STATUS_LABELS[suggestion.status], inline=True)
    embed.add_field(name="Auteur", value=author_value, inline=True)
    embed.add_field(name="Votes", value=f"👍 {up} · 👎 {down}", inline=True)
    if suggestion.source_url:
        embed.add_field(
            name="D'après", value=f"[ce message]({suggestion.source_url})", inline=False
        )

    if suggestion.status != "pending" and (suggestion.reason or suggestion.decided_by):
        details = []
        if suggestion.decided_by:
            details.append(f"Décision : <@{suggestion.decided_by}>")
        if suggestion.reason:
            details.append(f"Motif : {suggestion.reason}")
        embed.add_field(name="​", value="\n".join(details), inline=False)

    embed.timestamp = Timestamp.fromdatetime(suggestion.created_at)
    return embed


def suggestion_components(suggestion: Suggestion) -> list[ActionRow]:
    """👍 / 👎 while the vote is open, and the staff decisions still possible."""
    sugg_id, pending = suggestion.id, suggestion.status == "pending"
    rows = [
        ActionRow(
            Button(
                label="Pour",
                style=ButtonStyle.SUCCESS,
                emoji="👍",
                custom_id=f"{VOTE_PREFIX}:{sugg_id}:up",
                disabled=not pending,
            ),
            Button(
                label="Contre",
                style=ButtonStyle.DANGER,
                emoji="👎",
                custom_id=f"{VOTE_PREFIX}:{sugg_id}:down",
                disabled=not pending,
            ),
        )
    ]
    decisions = next_decisions(suggestion.status)
    if decisions:
        rows.append(
            ActionRow(
                *(
                    Button(
                        label=DECISION_BUTTONS[status][0],
                        emoji=DECISION_BUTTONS[status][1],
                        style=ButtonStyle.SECONDARY,
                        custom_id=f"{DECIDE_PREFIX}:{sugg_id}:{status}",
                    )
                    for status in decisions
                )
            )
        )
    return rows


def decision_text(suggestion: Suggestion, guild_name: str, link: str | None) -> str:
    """The DM its author gets: what was decided, why, and where."""
    label = STATUS_LABELS[suggestion.status].split(" ", 1)[1].lower()
    title = f" « {suggestion.title} »" if suggestion.title else ""
    lines = [f"💡 Ta suggestion **#{suggestion.id}**{title} sur **{guild_name}** est {label}."]
    if suggestion.reason:
        lines.append(f"Motif : {suggestion.reason}")
    if link:
        lines.append(f"🔗 {link}")
    return "\n".join(lines)


@dataclass
class Decider:
    """Who decides: their id (stored, the card mentions it) and the name the thread shows."""

    id: str
    name: str


@dataclass
class Decision:
    """What :func:`take_decision` did: the decided suggestion, or why there is none."""

    suggestion: Suggestion | None = None
    missing: bool = False
    # The status that stood when the decision came too late.
    current_status: str | None = None


async def take_decision(
    bot: Any,
    repo: Any,
    *,
    guild_id: str,
    guild_name: str,
    settings: dict,
    sugg_id: int,
    status: str,
    reason: str | None,
    decider: Decider,
) -> Decision:
    """Decide once, then show it: the card, the thread, the author's DM.

    The caller has checked the staff rule (``is_staff``) and the module.
    """
    suggestion = await repo.get(sugg_id)
    if suggestion is None:
        return Decision(missing=True)
    decided = await repo.decide(
        sugg_id,
        status,
        reason,
        decider.id,
        from_statuses=DECISIONS_FROM[status],  # type: ignore[index]
    )
    if decided is None:
        current = (await repo.get(sugg_id)) or suggestion
        return Decision(current_status=current.status)
    await show_decision(bot, guild_id, guild_name, decided, settings, decider)
    logger.info("Suggestion #%s -> %s by %s (guild %s)", sugg_id, status, decider.name, guild_id)
    return Decision(suggestion=decided)


async def show_decision(
    bot: Any,
    guild_id: str,
    guild_name: str,
    suggestion: Suggestion,
    settings: dict,
    decider: Decider,
) -> None:
    """Update the card, tell the thread and the author. Each step stands alone."""
    anonymous = bool(settings.get("anonymous", False))
    link = (
        jump_url(guild_id, suggestion.channel_id, suggestion.message_id)
        if suggestion.message_id
        else None
    )
    channel = await fetch_guild_channel(bot, guild_id, suggestion.channel_id)
    if suggestion.message_id and channel is not None and hasattr(channel, "fetch_message"):
        try:
            message = await channel.fetch_message(int(suggestion.message_id))
            if message is not None:
                await edit_message_if_changed(
                    message,
                    embeds=[build_embed(suggestion, anonymous=anonymous)],
                    components=suggestion_components(suggestion),
                    logger=logger,
                )
        except Exception as e:
            logger.warning("Could not update suggestion #%s message: %s", suggestion.id, e)
    if suggestion.thread_id:
        await _tell_thread(bot, guild_id, suggestion, decider)
    if suggestion.author_id != decider.id:
        try:
            _, author = await fetch_user_safe(bot, suggestion.author_id)
            if author is not None:
                await author.send(decision_text(suggestion, guild_name or "le serveur", link))
        except Exception as e:
            logger.info("Suggestion #%s author not told (DMs closed?): %s", suggestion.id, e)


async def _tell_thread(bot: Any, guild_id: str, suggestion: Suggestion, decider: Decider) -> None:
    thread = await fetch_guild_channel(bot, guild_id, suggestion.thread_id)
    if thread is None or not hasattr(thread, "send"):
        return
    line = f"{STATUS_LABELS[suggestion.status]} par {decider.name}"
    if suggestion.reason:
        line += f" : {suggestion.reason}"
    try:
        await thread.send(line, allowed_mentions=NO_PINGS)
        if suggestion.status in FINAL and hasattr(thread, "edit"):
            await thread.edit(archived=True, locked=True)
    except Exception as e:
        logger.warning("Could not post in suggestion #%s thread: %s", suggestion.id, e)


__all__ = [
    "DECIDE_PREFIX",
    "DECISION_BUTTONS",
    "FINAL",
    "STATUS_KINDS",
    "STATUS_LABELS",
    "VOTE_PREFIX",
    "Decider",
    "Decision",
    "build_embed",
    "decision_text",
    "show_decision",
    "suggestion_components",
    "take_decision",
]
