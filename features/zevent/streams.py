"""Zevent's streamers split between the LAN and online, and the viewers each side has.

The extension polls Twitch for who is live and how many watch (one snapshot per
refresh) and resolves the LAN/online index from the stats API; given those, the
split and the counts are here (``tests/test_zevent_streams.py``).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from features.zevent.stats import LAN, ONLINE, resolve_location


@dataclass
class StreamerInfo:
    display_name: str
    twitch_name: str
    is_online: bool
    location: str
    donation_amount: float = 0.0
    """Euros raised, used to rank which offline streamers get a slot."""


def _donation(stream: dict) -> float:
    amount = (stream.get("donationAmount") or {}) if isinstance(stream, dict) else {}
    number = amount.get("number") if isinstance(amount, dict) else None
    try:
        return float(number or 0)
    except (TypeError, ValueError):
        return 0.0


def categorize(
    streams: list[dict], index: dict[str, str], live: set[str]
) -> dict[str, dict[str, Any]]:
    """The streamers by location (:class:`StreamerInfo` by name), plus ``_totals`` (counts).

    The online ones are ordered rather than truncated: the embed keeps as many
    as the message's budget allows, so what is dropped should be the least
    interesting. Live streamers first, then the biggest fundraisers; the name
    breaks ties, so the selection stays stable from one refresh to the next.
    """
    out: dict[str, dict[str, Any]] = {LAN: {}, ONLINE: {}, "_totals": {LAN: 0, ONLINE: 0}}
    for stream in streams:
        location = resolve_location(stream, index)
        login = str(stream.get("twitch", "")).lower()
        name = stream.get("display", "Unknown")
        out[location][name] = StreamerInfo(name, login, login in live, location, _donation(stream))
        out["_totals"][location] += 1
    ordered = sorted(
        out[ONLINE].values(),
        key=lambda s: (not s.is_online, -s.donation_amount, s.display_name.lower()),
    )
    out[ONLINE] = {s.display_name: s for s in ordered}
    return out


def _spaced(n: int) -> str:
    return f"{n:,}".replace(",", " ")


def viewers_by_location(
    streams: list[dict], index: dict[str, str], viewers: dict[str, int]
) -> dict[str, str]:
    """How many watch the LAN, the online streamers and both, as text (``12 345``)."""
    counts = {LAN: 0, ONLINE: 0}
    for stream in streams:
        login = str(stream.get("twitch") or "").lower()
        if login:
            counts[resolve_location(stream, index)] += viewers.get(login, 0)
    return {
        "LAN": _spaced(counts[LAN]),
        "Online": _spaced(counts[ONLINE]),
        "Total": _spaced(counts[LAN] + counts[ONLINE]),
    }


UNKNOWN_VIEWERS = {"LAN": "N/A", "Online": "N/A", "Total": "N/A"}

__all__ = ["UNKNOWN_VIEWERS", "StreamerInfo", "categorize", "viewers_by_location"]
