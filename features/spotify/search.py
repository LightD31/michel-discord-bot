"""Autocomplete choices for the Spotify song pickers (``/musique ajouter``, ``/musique proposer``).

The extension runs the searches and hands the raw items here, to be shown as choices
and kept a while (:class:`RecentSearches`). No Spotify calls here.
"""

import time
from collections.abc import Callable
from datetime import timedelta
from typing import Any

# Discord caps a choice's name at 100 characters.
MAX_CHOICE_NAME = 100
# Sentinel value the commands treat as "no real track picked".
NO_TRACK = "error"

# A shorter search finds anything, and costs Spotify a call per letter.
MIN_QUERY = 3
_URI_PREFIX = "spotify:track:"

PROMPT = "Tape le nom d'une chanson"
TOO_SHORT = f"Continue : il faut au moins {MIN_QUERY} caractères"
NO_RESULT = "Aucun résultat"
UNAVAILABLE = "Spotify ne répond pas : réessaie dans un instant"
NOT_CONNECTED = "Spotify n'est pas connecté ici : un admin le connecte depuis le dashboard"


def limited(until: str) -> str:
    """What a picker says while Spotify refuses the server's calls, until *until*."""
    return f"Spotify demande une pause : réessaie après {until}"


def clean_query(typed: str | None) -> str:
    """What a member typed, without the spaces around it or doubled."""
    return " ".join((typed or "").split())


class RecentSearches:
    """The last searches' answers, and the tracks in them, for *ttl*.

    A search typed again isn't sent again, and the song a member picks is known
    without asking Spotify, even while it limits the server. In memory only.
    """

    def __init__(
        self,
        *,
        ttl: timedelta = timedelta(hours=1),
        max_searches: int = 200,
        now: Callable[[], float] = time.monotonic,
    ) -> None:
        self._ttl = ttl.total_seconds()
        self._max = max_searches
        self._now = now
        # (server, search) → (when, its tracks), oldest first.
        self._searches: dict[tuple[str, str], tuple[float, list[dict[str, Any]]]] = {}

    def _forget_old(self) -> None:
        oldest = self._now() - self._ttl
        for key, (at, _) in list(self._searches.items()):
            if at > oldest and len(self._searches) <= self._max:
                break
            del self._searches[key]

    def add(self, guild_id: str, query: str, items: list[dict[str, Any]]) -> None:
        key = (guild_id, query.casefold())
        self._searches.pop(key, None)
        self._searches[key] = (self._now(), items)
        self._forget_old()

    def search(self, guild_id: str, query: str) -> list[dict[str, Any]] | None:
        """The tracks *query* found, ``None`` when it must be asked."""
        self._forget_old()
        found = self._searches.get((guild_id, query.casefold()))
        return found[1] if found else None

    def track(self, guild_id: str, picked: str) -> dict[str, Any] | None:
        """The track of a choice (its URI, or its id), if a recent search showed it."""
        self._forget_old()
        track_id = picked.removeprefix(_URI_PREFIX)
        for (guild, _), (_, items) in reversed(self._searches.items()):
            if guild == guild_id:
                for item in items:
                    if item.get("id") == track_id:
                        return item
        return None


def placeholder(message: str) -> list[dict[str, str | int | float]]:
    """A single unpickable choice carrying *message*."""
    return [{"name": message, "value": NO_TRACK}]


def track_choices(items: list[dict[str, Any]]) -> list[dict[str, str | int | float]]:
    """Turn Spotify search items into ``{"name", "value"}`` autocomplete choices."""
    if not items:
        return placeholder(NO_RESULT)
    return [
        {
            "name": (
                f"{item['artists'][0]['name']} - {item['name']} (Album: {item['album']['name']})"
            )[:MAX_CHOICE_NAME],
            "value": item["uri"],
        }
        for item in items
    ]


__all__ = [
    "MIN_QUERY",
    "NO_RESULT",
    "NO_TRACK",
    "NOT_CONNECTED",
    "PROMPT",
    "TOO_SHORT",
    "UNAVAILABLE",
    "RecentSearches",
    "clean_query",
    "limited",
    "placeholder",
    "track_choices",
]
