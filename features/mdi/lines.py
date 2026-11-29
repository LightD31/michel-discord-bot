"""The text of MDI's schedule and match embeds, built from a :class:`MatchSnapshot`.

Pure text, no Discord object: the extension (``extensions/mdi/embeds.py``) puts
these lines in its embeds. Tested against snapshots built in the test
(``tests/test_mdi_lines.py``).
"""

from __future__ import annotations

from features.mdi.client import GameSnapshot, MatchSnapshot, TeamRef
from src.core.text import format_discord_timestamp

STATUS_EMOJI_SCHEDULED = "🟡"
STATUS_EMOJI_LIVE = "🔴"
STATUS_EMOJI_TERMINAL_WIN = "🏆"
STATUS_EMOJI_TERMINAL_LOSS = "❌"
STATUS_EMOJI_TERMINAL_NEUTRAL = "🏁"
# Discord refuses a field value longer than this.
FIELD_LIMIT = 1024


def match_phase(match: MatchSnapshot) -> str:
    """``"scheduled"``, ``"live"`` or ``"terminal"``.

    Raider.IO flips every game's status from ``"skip"`` to in-progress at once
    when a match begins (not one by one as games finish), so any game status
    other than ``"skip"`` / ``"unstarted"`` says the match is live.
    """
    if match.is_terminal:
        return "terminal"
    if match.status and match.status != "unstarted":
        return "live"
    if any(g.status not in ("skip", "unstarted", "") for g in match.games):
        return "live"
    if any(g.winner_team_id is not None for g in match.games):
        return "live"
    return "scheduled"


def position_label(match: MatchSnapshot) -> str:
    """A short label: ``WB R1``, ``LB R2``, ``3e place``, ``Tiebreaker``."""
    if match.position == "upper":
        return f"WB R{match.round}"
    if match.position == "lower":
        return f"LB R{match.round}"
    if match.position == "thirdplace":
        return "3e place"
    if match.position:
        return match.position.capitalize()
    return f"Round {match.round}"


def outcome_emoji(match: MatchSnapshot, team: TeamRef | None) -> str:
    """The followed team's result: won, lost, or neither known."""
    if team is not None and match.winner_team_id == team.id:
        return STATUS_EMOJI_TERMINAL_WIN
    if team is not None and match.winner_team_id is not None:
        return STATUS_EMOJI_TERMINAL_LOSS
    return STATUS_EMOJI_TERMINAL_NEUTRAL


def schedule_line(match: MatchSnapshot, team: TeamRef | None) -> str:
    """A match in the planning: its state, the opponent, the score, then when."""
    phase = match_phase(match)
    if phase == "terminal":
        emoji = outcome_emoji(match, team)
    elif phase == "live":
        emoji = STATUS_EMOJI_LIVE
    else:
        emoji = STATUS_EMOJI_SCHEDULED
    opponent = match.opponent_of(team.id) if team is not None else None
    parts = [f"{emoji} vs **{opponent.name if opponent else 'TBD'}**", f"`{position_label(match)}`"]
    if phase != "scheduled" and team is not None:
        mine = match.games_won_by(team.id)
        theirs = sum(
            1 for g in match.games if g.winner_team_id is not None and g.winner_team_id != team.id
        )
        parts.append(f"**{mine} – {theirs}**")
    head = " — ".join(parts)
    if match.starts_at is None:
        return head
    return (
        f"{head}\n-# {format_discord_timestamp(match.starts_at, 'F')}"
        f" · {format_discord_timestamp(match.starts_at, 'R')}"
    )


def chunk_lines(text: str, limit: int = FIELD_LIMIT) -> list[str]:
    """*text* cut between lines into pieces of at most *limit* characters."""
    if len(text) <= limit:
        return [text]
    chunks: list[str] = []
    current: list[str] = []
    size = 0
    for line in text.splitlines():
        extra = len(line) + (1 if current else 0)
        if current and size + extra > limit:
            chunks.append("\n".join(current))
            current, size = [line], len(line)
        else:
            current.append(line)
            size += extra
    if current:
        chunks.append("\n".join(current))
    return chunks


def score_heading(match: MatchSnapshot) -> str:
    """``## **A**  2 — 1  **B**``."""
    first, second = match.first_team, match.second_team
    first_wins = sum(1 for g in match.games if first and g.winner_team_id == first.id)
    second_wins = sum(1 for g in match.games if second and g.winner_team_id == second.id)
    return (
        f"## **{first.name if first else 'TBD'}**  {first_wins} — {second_wins}  "
        f"**{second.name if second else 'TBD'}**"
    )


def team_line(team: TeamRef) -> str:
    """``#3 **Name** (EU)``."""
    seed = f"#{team.seed} " if team.seed is not None else ""
    region = f" ({team.region_short})" if team.region_short else ""
    return f"{seed}**{team.name}**{region}"


def clock_time(total: int | None) -> str:
    """Seconds as ``M:SS``; ``—`` when unknown."""
    if total is None:
        return "—"
    return f"{total // 60}:{total % 60:02d}"


def team_summary(name: str, deaths: int, total: int | None, *, winner: bool) -> str:
    """``**Name** (0 💀) 12:24``, the name in bold for the dungeon's winner."""
    return f"{f'**{name}**' if winner else name} ({deaths} 💀) {clock_time(total)}"


def splits_lines(first: tuple[int, ...], second: tuple[int, ...]) -> str:
    """One subtext line per split, the faster time in bold."""
    lines: list[str] = []
    for i in range(max(len(first), len(second))):
        t1 = first[i] if i < len(first) else None
        t2 = second[i] if i < len(second) else None
        s1, s2 = clock_time(t1), clock_time(t2)
        if t1 is not None and t2 is not None:
            if t1 < t2:
                s1 = f"**{s1}**"
            elif t2 < t1:
                s2 = f"**{s2}**"
        lines.append(f"-# ↳ S{i + 1}  {s1}  ·  {s2}")
    return "\n".join(lines)


def game_line(game: GameSnapshot, match: MatchSnapshot, team: TeamRef | None = None) -> str:
    """A dungeon of the match: to come, under way, or won (by whom, from *team*'s side)."""
    dungeon = game.dungeon_name or game.dungeon_short_name or "Donjon TBD"
    level = f" +{game.mythic_level}" if game.mythic_level else ""
    first, second = match.first_team, match.second_team
    first_name = first.name if first else "T1"
    second_name = second.name if second else "T2"
    if game.winner_team_id is None:
        if game.status == "unstarted":
            return f"🟡 `G{game.game_order}` **{dungeon}{level}** *(à venir)*"
        header = f"🔴 `G{game.game_order}` **{dungeon}{level}** *en cours*"
        first_won = second_won = False
    else:
        # From the followed team's side: 🏆 won, ❌ lost; 🏆 when no team is followed.
        marker = (
            STATUS_EMOJI_TERMINAL_LOSS
            if team is not None and game.winner_team_id != team.id
            else STATUS_EMOJI_TERMINAL_WIN
        )
        header = f"{marker} `G{game.game_order}` **{dungeon}{level}**"
        first_won = first is not None and game.winner_team_id == first.id
        second_won = second is not None and game.winner_team_id == second.id
    teams = (
        f"{team_summary(first_name, game.first_team_deaths, game.first_team_total_seconds, winner=first_won)}"
        f" vs "
        f"{team_summary(second_name, game.second_team_deaths, game.second_team_total_seconds, winner=second_won)}"
    )
    splits = splits_lines(game.first_team_splits, game.second_team_splits)
    return "\n".join(p for p in (header, teams, splits) if p)


def games_block(match: MatchSnapshot, team: TeamRef | None) -> str:
    """Every dungeon played or to come; the skipped ones left out."""
    return "\n".join(game_line(g, match, team) for g in match.games if g.status != "skip")


def watch_link(match: MatchSnapshot) -> str:
    """A Markdown link to the match's YouTube video, or ``""``."""
    for game in match.games:
        if game.video_id and (game.video_type or "").lower() == "youtube":
            return f"[YouTube](https://youtu.be/{game.video_id})"
    return ""


__all__ = [
    "FIELD_LIMIT",
    "STATUS_EMOJI_LIVE",
    "STATUS_EMOJI_SCHEDULED",
    "STATUS_EMOJI_TERMINAL_LOSS",
    "STATUS_EMOJI_TERMINAL_NEUTRAL",
    "STATUS_EMOJI_TERMINAL_WIN",
    "chunk_lines",
    "clock_time",
    "game_line",
    "games_block",
    "match_phase",
    "outcome_emoji",
    "position_label",
    "schedule_line",
    "score_heading",
    "splits_lines",
    "team_line",
    "team_summary",
    "watch_link",
]
