"""Autocomplete choices for the song pickers (``/musique ajouter``, ``/musique proposer``).

Pure formatting: the extension runs the search and hands the raw items here.
"""

from typing import Any

from features.spotify.songs import DEEZER, song_id_from

# Discord caps a choice's name at 100 characters.
MAX_CHOICE_NAME = 100
# Sentinel value the commands treat as "no real track picked".
NO_TRACK = "error"

PROMPT = "Tape le nom d'une chanson"
NO_RESULT = "Aucun résultat"
UNAVAILABLE = "Spotify ne répond pas : réessaie dans un instant"
DEEZER_UNAVAILABLE = "La recherche ne répond pas : réessaie dans un instant"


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


def deezer_choices(rows: list[dict[str, Any]]) -> list[dict[str, str | int | float]]:
    """Turn Deezer's search results into choices; the value is the song's id (``songs.py``)."""
    choices: list[dict[str, str | int | float]] = []
    for row in rows:
        artist = (row.get("artist") or {}).get("name") or ""
        album = (row.get("album") or {}).get("title") or ""
        name = f"{artist} - {row.get('title')} (Album: {album})"[:MAX_CHOICE_NAME]
        choices.append({"name": name, "value": song_id_from(DEEZER, str(row.get("id")))})
    return choices or placeholder(NO_RESULT)


__all__ = [
    "DEEZER_UNAVAILABLE",
    "NO_RESULT",
    "NO_TRACK",
    "PROMPT",
    "UNAVAILABLE",
    "deezer_choices",
    "placeholder",
    "track_choices",
]
