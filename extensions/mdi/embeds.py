"""EmbedsMixin — embed builders for MDI.

Three variants of the per-match embed (programmé / en direct / terminé) and one
schedule embed listing every Mandatory match.
"""

from __future__ import annotations

from interactions import Embed, Timestamp

from features.mdi import MatchSnapshot, TeamRef, lines
from src.core.text import format_discord_timestamp
from src.discord_ext.look import Kind, card, sign

from ._common import (
    STATUS_EMOJI_LIVE,
    STATUS_EMOJI_SCHEDULED,
    STATUS_EMOJI_TERMINAL_LOSS,
    STATUS_EMOJI_TERMINAL_NEUTRAL,
    STATUS_EMOJI_TERMINAL_WIN,
)

EVENT_TITLE = "MDI Midnight Season 1"
# The terminal embed's colour and verdict, by the followed team's result.
VERDICTS: dict[str, tuple[Kind, str]] = {
    STATUS_EMOJI_TERMINAL_WIN: ("success", "VICTOIRE 🎉"),
    STATUS_EMOJI_TERMINAL_LOSS: ("error", "DÉFAITE 😢"),
    STATUS_EMOJI_TERMINAL_NEUTRAL: ("neutral", "Match terminé"),
}


class EmbedsMixin:
    """Mixin: builds the schedule embed and the per-match embed (3 variants)."""

    # ── Author / heading helpers ─────────────────────────────────────────────

    @staticmethod
    def _author_label(phase: str) -> str:
        if phase == "live":
            return f"🔴 LIVE · {EVENT_TITLE}"
        if phase == "terminal":
            return f"🏁 Terminé · {EVENT_TITLE}"
        if phase == "schedule":
            return f"📅 Planning · {EVENT_TITLE}"
        return f"🟡 À venir · {EVENT_TITLE}"

    @classmethod
    def _set_event_author(
        cls, embed: Embed, event_url: str | None, phase: str, icon_url: str | None = None
    ) -> None:
        """Attach the event's branded author block at the top of *embed*.

        ``icon_url`` comes from the guild config — no icon is baked into the
        code, so an unset field simply renders the author line without one.
        """
        embed.set_author(
            name=cls._author_label(phase),
            url=event_url,
            icon_url=icon_url or None,
        )

    _match_phase = staticmethod(lines.match_phase)

    # ── Schedule embed ───────────────────────────────────────────────────────

    def _build_schedule_embed(
        self,
        team: TeamRef | None,
        team_slug: str,
        matches: list[MatchSnapshot],
        event_url: str | None = None,
        icon_url: str | None = None,
    ) -> Embed:
        """Build the pinned planning embed."""
        team_name = team.name if team else team_slug.capitalize()
        title = f"📅 {team_name} — {EVENT_TITLE}"
        description = f"Suivi automatique des matchs de **{team_name}**."
        embed = card("moduleMDI", title=title, description=description, timestamp=Timestamp.now())
        if event_url:
            embed.url = event_url
        if team and team.icon_logo_url:
            embed.set_thumbnail(url=team.icon_logo_url)
        self._set_event_author(embed, event_url, "schedule", icon_url)

        if not matches:
            embed.add_field(
                name="Aucun match",
                value="Pas de match trouvé pour cette équipe pour l'instant.",
                inline=False,
            )
            return embed

        # Group by bracket while preserving sort order
        groups: dict[str, list[MatchSnapshot]] = {}
        bracket_titles: dict[str, str] = {}
        for match in matches:
            groups.setdefault(match.bracket_slug, []).append(match)
            bracket_titles.setdefault(match.bracket_slug, match.bracket_title)

        for slug, group_matches in groups.items():
            bracket_title = bracket_titles.get(slug, slug)
            # Team ids are per-bracket on Raider.IO — resolve the ref from each
            # match so win/loss and opponent detection stay correct across brackets.
            blocks: list[str] = [
                lines.schedule_line(match, match.team_by_slug(team_slug) or team)
                for match in group_matches
            ]
            value = "\n".join(blocks) if blocks else "—"
            # Discord limits each field value to 1024 characters; chunk if needed.
            for chunk_index, chunk in enumerate(lines.chunk_lines(value)):
                name = bracket_title if chunk_index == 0 else f"{bracket_title} (suite)"
                embed.add_field(name=name, value=chunk, inline=False)

        return embed

    # ── Match embed (3 variants) ─────────────────────────────────────────────

    def _build_match_embed(
        self,
        match: MatchSnapshot,
        team: TeamRef | None,
        event_url: str | None = None,
        icon_url: str | None = None,
    ) -> Embed:
        """Build the embed for a single match in its current phase."""
        phase = self._match_phase(match)
        if phase == "terminal":
            return self._build_terminal_embed(match, team, event_url, icon_url)
        if phase == "live":
            return self._build_live_embed(match, team, event_url, icon_url)
        return self._build_scheduled_embed(match, team, event_url, icon_url)

    def _embed_title(self, match: MatchSnapshot, prefix_emoji: str = "") -> str:
        first = match.first_team.name if match.first_team else "TBD"
        second = match.second_team.name if match.second_team else "TBD"
        prefix = f"{prefix_emoji} " if prefix_emoji else ""
        return f"{prefix}{first} vs {second}"

    @staticmethod
    def _bracket_line(match: MatchSnapshot) -> str:
        return (
            f"**{match.bracket_title}** — {lines.position_label(match)} · Match {match.match_order}"
        )

    def _build_scheduled_embed(
        self,
        match: MatchSnapshot,
        team: TeamRef | None,
        event_url: str | None,
        icon_url: str | None = None,
    ) -> Embed:
        embed = card(
            "moduleMDI",
            "warning",
            title=self._embed_title(match, STATUS_EMOJI_SCHEDULED),
            timestamp=Timestamp.now(),
        )
        if event_url:
            embed.url = event_url

        desc_lines = [self._bracket_line(match)]
        if match.starts_at is not None:
            desc_lines.append(f"**{format_discord_timestamp(match.starts_at, 'F')}**")
            desc_lines.append(f"-# Coup d'envoi {format_discord_timestamp(match.starts_at, 'R')}")
        embed.description = "\n".join(desc_lines)

        if match.first_team and match.second_team:
            embed.add_field(name="Affiche", value=lines.team_line(match.first_team), inline=True)
            embed.add_field(name="\u200b", value="**vs**", inline=True)
            embed.add_field(name="\u200b", value=lines.team_line(match.second_team), inline=True)

        if team and team.icon_logo_url:
            embed.set_thumbnail(url=team.icon_logo_url)
        self._set_event_author(embed, event_url, "scheduled", icon_url)
        return embed

    def _build_live_embed(
        self,
        match: MatchSnapshot,
        team: TeamRef | None,
        event_url: str | None,
        icon_url: str | None = None,
    ) -> Embed:
        embed = card(
            "moduleMDI",
            "error",
            title=self._embed_title(match, STATUS_EMOJI_LIVE),
            timestamp=Timestamp.now(),
        )
        if event_url:
            embed.url = event_url

        desc_lines = [self._bracket_line(match), lines.score_heading(match)]
        sub_parts = ["En cours"]
        if match.starts_at is not None:
            sub_parts.append(f"début {format_discord_timestamp(match.starts_at, 'R')}")
        watch = lines.watch_link(match)
        if watch:
            sub_parts.append(f"📺 {watch}")
        desc_lines.append(f"-# {' · '.join(sub_parts)}")
        embed.description = "\n".join(desc_lines)

        games_text = lines.games_block(match, team)
        if games_text:
            embed.add_field(name="Donjons", value=games_text, inline=False)

        if team and team.icon_logo_url:
            embed.set_thumbnail(url=team.icon_logo_url)
        self._set_event_author(embed, event_url, "live", icon_url)
        sign(embed, "moduleMDI", "Mise à jour automatique")
        return embed

    def _build_terminal_embed(
        self,
        match: MatchSnapshot,
        team: TeamRef | None,
        event_url: str | None,
        icon_url: str | None = None,
    ) -> Embed:
        emoji = lines.outcome_emoji(match, team)
        kind, verdict = VERDICTS[emoji]

        embed = card(
            "moduleMDI",
            kind,
            title=f"{emoji} {self._embed_title(match)}",
            timestamp=Timestamp.now(),
        )
        if event_url:
            embed.url = event_url

        desc_lines = [
            self._bracket_line(match),
            lines.score_heading(match),
            f"**{emoji} {verdict}**",
        ]
        watch = lines.watch_link(match)
        if watch:
            desc_lines.append(f"-# 📺 Replay : {watch}")
        embed.description = "\n".join(desc_lines)

        games_text = lines.games_block(match, team)
        if games_text:
            embed.add_field(name="Donjons", value=games_text, inline=False)

        if team and team.icon_logo_url:
            embed.set_thumbnail(url=team.icon_logo_url)
        self._set_event_author(embed, event_url, "terminal", icon_url)
        sign(embed, "moduleMDI", "Match terminé")
        return embed
