"""The Olympics medal table: read from the API's payload, and written as text.

The extension fetches ``MEDALS_PATH`` and builds the embeds; what is in between
is here, plain data and plain text, so it is tested against a recorded payload
(``tests/data/olympics/medals.json``).
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Any

MEDAL_ORDER = {"ME_GOLD": 0, "ME_SILVER": 1, "ME_BRONZE": 2}


def standings(payload: Any) -> list[dict[str, Any]]:
    """The medal table, one entry per country, in the API's order (by rank)."""
    if not isinstance(payload, dict):
        return []
    table = (payload.get("medalStandings") or {}).get("medalsTable") or []
    return [c for c in table if isinstance(c, dict)]


def country_standing(table: list[dict[str, Any]], code: str) -> dict[str, Any] | None:
    """The entry of the country whose IOC code is *code*."""
    return next((c for c in table if c.get("organisation") == code), None)


def country_medals(country: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Every medal the country won, each with its discipline's name and code.

    Copies: the payload a caller holds is left as it was.
    """
    if not country:
        return []
    return [
        {
            **winner,
            "disciplineName": discipline.get("name", ""),
            "disciplineCode": discipline.get("code", ""),
        }
        for discipline in country.get("disciplines") or []
        for winner in discipline.get("medalWinners") or []
    ]


def medal_key(medal: dict[str, Any]) -> str:
    """What tells one medal from another: its event, its colour, who won it."""
    return (
        f"{medal.get('eventCode', '')}_{medal.get('medalType', '')}"
        f"_{medal.get('competitorCode', '')}"
    )


def totals(country: dict[str, Any] | None) -> dict[str, int]:
    """The country's gold, silver, bronze and total (zeros when it has none)."""
    found: dict[str, Any] = next(
        (n for n in (country or {}).get("medalsNumber") or [] if n.get("type") == "Total"), {}
    )
    return {k: int(found.get(k, 0) or 0) for k in ("gold", "silver", "bronze", "total")}


def totals_text(counts: dict[str, int], *, bold_total: bool = True) -> str:
    total = f"Total : {counts['total']}"
    if bold_total:
        total = f"**{total}**"
    return f"🥇 {counts['gold']} | 🥈 {counts['silver']} | 🥉 {counts['bronze']} | {total}"


def by_colour(medals: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Gold, then silver, then bronze; by date within each."""
    return sorted(
        medals, key=lambda m: (MEDAL_ORDER.get(m.get("medalType", ""), 3), m.get("date", ""))
    )


def short_date(date: str) -> str:
    """``2026-02-14`` → ``14/02``; anything else as it came."""
    try:
        return datetime.strptime(date, "%Y-%m-%d").strftime("%d/%m")
    except ValueError:
        return date


def long_date(date: str) -> str:
    """``2026-02-14`` → ``14/02/2026``; anything else as it came."""
    try:
        return datetime.strptime(date, "%Y-%m-%d").strftime("%d/%m/%Y")
    except ValueError:
        return date


def medal_line(
    medal: dict[str, Any], emojis: dict[str, str], *, who: str, team: str
) -> tuple[str, str]:
    """A medal as a field: ``🥇 Biathlon — Sprint`` and ``Name • 14/02``.

    *who* stands in for a missing athlete's name, *team* for a team's.
    """
    emoji = emojis.get(medal.get("medalType", ""), "🏅")
    name = f"{emoji} {medal.get('disciplineName', '')} — {medal.get('eventDescription', '?')}"
    value = team if medal.get("competitorType") == "T" else medal.get("competitorDisplayName", who)
    if medal.get("date"):
        value += f" • {short_date(medal['date'])}"
    return name, value


def standings_table(
    table: list[dict[str, Any]], top_n: int, *, highlight: str, flag: Callable[[str], str]
) -> str:
    """The top *top_n* countries as a fixed-width table; *highlight*'s row is marked."""
    lines = [
        "```",
        f"{'#':>2} {'Pays':<15} {'🥇':>2} {'🥈':>2} {'🥉':>2} {' Tot':>4}",
        "─" * 37,
    ]
    for country in table[:top_n]:
        org = country.get("organisation", "???")
        counts = totals(country)
        marker = "◄" if org == highlight else ""
        lines.append(
            f"{country.get('rank', '-'):>2} {flag(org)} {country.get('description', org):<12} "
            f"{counts['gold']:>3} {counts['silver']:>3} {counts['bronze']:>3} "
            f"{counts['total']:>4}{marker}"
        )
    lines.append("```")
    return "\n".join(lines)


def rank_text(rank: Any) -> str:
    """``1`` → ``1er``, ``3`` → ``3e``."""
    return f"{rank}{'er' if rank == 1 else 'e'}"


__all__ = [
    "MEDAL_ORDER",
    "by_colour",
    "country_medals",
    "country_standing",
    "long_date",
    "medal_key",
    "medal_line",
    "rank_text",
    "short_date",
    "standings",
    "standings_table",
    "totals",
    "totals_text",
]
