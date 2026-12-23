"""The Spotify extension's embeds: a song, with its audio extract, and a vote's tally."""

import asyncio
import io
import re
from datetime import datetime
from enum import Enum
from typing import Any

import interactions

from features.spotify.songs import credit
from src.core import clock
from src.core import logging as logutil
from src.core.errors import is_expected_failure
from src.core.http import http_client
from src.discord_ext.look import Kind, card, sign
from src.integrations.spotify import cover_url

from ._common import DASHBOARD_LABEL, guild_links

logger = logutil.init_logger(__name__)


class EmbedType(Enum):
    ADD = "add"
    DELETE = "delete"
    VOTE = "vote"
    VOTE_WIN = "vote_win"
    VOTE_LOSE = "vote_lose"
    INFOS = "infos"
    VOTE_ADD = "vote_add"


TITLE_FIELD = "Titre"
PREVIEW_LABEL = "Écouter un extrait"
# Spotify now and then serves the embed page without the preview (a daily vote
# opened right after an outage went out without its extract), so it is asked
# again a couple of times before the poll goes out without one.
PREVIEW_ATTEMPTS = 3
PREVIEW_RETRY_DELAY = 2.0  # seconds between two attempts
_AUDIO_PREVIEW = re.compile(r"\"audioPreview\":{\"url\":\"(.*?)\"}")


def preview_link(preview_url: str) -> str:
    """The line added under a track's title in the ``Titre`` field."""
    return f"\n([{PREVIEW_LABEL}]({preview_url}))"


async def fetch_audio_preview(track_id: str) -> tuple[str | None, interactions.File | None]:
    """Find a track's 30-second extract on its Spotify embed page and download it.

    Returns ``(url, file)``; ``file`` is ``None`` when the download failed and
    both are ``None`` when no attempt found an extract, which is logged so a
    message posted without one says why. An outage is retried like a page
    without an extract, then given up: the extract is never worth a failed post.
    """
    embed_url = f"https://open.spotify.com/embed/track/{track_id}"
    session = await http_client.session()
    found: str | None = None
    for attempt in range(1, PREVIEW_ATTEMPTS + 1):
        if attempt > 1:
            await asyncio.sleep(PREVIEW_RETRY_DELAY)
        try:
            async with session.get(embed_url) as response:
                status = response.status
                content = await response.text()
            match = _AUDIO_PREVIEW.search(content)
            if match is None:
                logger.info(
                    "Extrait de %s : absent de la page Spotify (HTTP %s, essai %s/%s)",
                    track_id,
                    status,
                    attempt,
                    PREVIEW_ATTEMPTS,
                )
                continue
            found = match.group(1)
            async with session.get(found) as resp:
                if resp.status == 200:
                    audio = await resp.read()
                    return found, interactions.File(file_name="preview.mp3", file=io.BytesIO(audio))
                logger.info(
                    "Extrait de %s : téléchargement refusé (HTTP %s, essai %s/%s)",
                    track_id,
                    resp.status,
                    attempt,
                    PREVIEW_ATTEMPTS,
                )
        except Exception as e:
            if not is_expected_failure(e):
                raise
            logger.info(
                "Extrait de %s : Spotify injoignable (essai %s/%s) : %s",
                track_id,
                attempt,
                PREVIEW_ATTEMPTS,
                e,
            )
    if found is None:
        logger.warning(
            "Pas d'extrait audio pour %s après %s essais : message sans extrait",
            track_id,
            PREVIEW_ATTEMPTS,
        )
    else:
        logger.warning("Extrait de %s introuvable au téléchargement : lien seul", track_id)
    return found, None


async def add_missing_preview(embed: interactions.Embed, track_id: str) -> interactions.File | None:
    """Give a poll posted without its extract another try, on a copied embed.

    Adds the link to the ``Titre`` field and returns the file to attach, or
    ``None`` when the poll already has its extract or Spotify still has none.
    """
    field = next((f for f in embed.fields or [] if f.name == TITLE_FIELD), None)
    if field is None or PREVIEW_LABEL in field.value:
        return None
    preview_url, preview_file = await fetch_audio_preview(track_id)
    if preview_url:
        field.value += preview_link(preview_url)
        logger.info("Extrait de %s ajouté au vote après coup", track_id)
    return preview_file


def _linked(thing: dict[str, Any]) -> str:
    """The name of a track, an artist or an album, linked when Spotify gives its page."""
    name = str(thing.get("name") or "")
    url = (thing.get("external_urls") or {}).get("spotify")
    return f"[{name}]({url})" if name and url else name


async def embed_song(
    song: dict,
    track: dict,
    embedtype: EmbedType,
    time: datetime,
    person: str | None = None,
    icon: str | None = None,
    guild_id: str | int | None = None,
) -> tuple[interactions.Embed, interactions.File | None]:
    """Build a Discord embed describing a song, plus an optional preview file.

    *track* is Spotify's answer, or :func:`stored_track` without one.

    ``guild_id`` selects the guild's configured dashboard/playlist links; the
    corresponding field is omitted when the guild left the link empty.
    """
    if not person:
        person = song.get("added_by", "")
    by = credit(person)
    links = guild_links(guild_id)
    icon = icon or links.icon

    embed_settings = {
        EmbedType.ADD: {
            "title": "Chanson ajoutée à la playlist",
            "footer": f"Ajoutée par {person}",
            "kind": "info",
        },
        EmbedType.DELETE: {
            "title": "Chanson supprimée de la playlist",
            "footer": "",
            "kind": "error",
        },
        EmbedType.VOTE: {
            "title": (
                f"Vote ouvert jusqu'à "
                f"{interactions.utils.timestamp_converter(time).format(interactions.TimestampStyles.RelativeTime)}"
            ),
            "footer": "Nettoyeur de playlist",
            "kind": "warning",
        },
        EmbedType.VOTE_WIN: {
            "title": "Résultat du vote",
            "footer": "",
            "kind": "success",
        },
        EmbedType.VOTE_LOSE: {
            "title": "Résultat du vote",
            "footer": "",
            "kind": "error",
        },
        EmbedType.INFOS: {
            "title": "Informations sur la chanson",
            "footer": "",
            "kind": "info",
        },
        EmbedType.VOTE_ADD: {
            "title": (
                f"Vote ouvert jusqu'à "
                f"{interactions.utils.timestamp_converter(time).format(interactions.TimestampStyles.RelativeTime)}"
            ),
            "footer": "",
            "kind": "warning",
        },
    }

    settings = embed_settings.get(embedtype)
    if not settings:
        raise ValueError("Invalid embed type")

    embed = card(
        "moduleSpotify",
        settings["kind"],  # type: ignore[arg-type]
        title=settings["title"],
        author=False,
    )
    cover = cover_url(track)
    if cover:
        embed.set_thumbnail(url=cover)

    preview_url, preview_file = await fetch_audio_preview(track["id"])
    preview_text = preview_link(preview_url) if preview_url else ""

    embed.add_field(
        name=TITLE_FIELD,
        value=f"{_linked(track)}{preview_text}",
        inline=True,
    )
    embed.add_field(
        name="Artiste",
        value=", ".join(_linked(artist) for artist in track["artists"]) or "Inconnu",
        inline=True,
    )
    embed.add_field(
        name="Album",
        value=_linked(track["album"]) or "Inconnu",
        inline=True,
    )

    if embedtype not in {EmbedType.ADD, EmbedType.VOTE_ADD}:
        embed.add_field(
            name="\u200b",
            value=(
                f"Initialement ajoutée par {by}"
                f"{' (ou pas)' if person == '108967780224614400' else ''}"
            ),
            inline=False,
        )

    if embedtype == EmbedType.VOTE_ADD:
        embed.add_field(name="\u200b", value=f"Proposée par <@{person}>", inline=False)
        embed.add_field(name="Votes", value=f"1 vote (<@{person}>)", inline=False)

    if embedtype == EmbedType.VOTE:
        embed.add_field(name="Votes", value="Pas encore de votes", inline=False)
        if links.dashboard:
            embed.add_field(
                name="\u200b",
                value=f"{DASHBOARD_LABEL} : {links.dashboard}",
                inline=False,
            )

    if embedtype in {EmbedType.ADD, EmbedType.DELETE}:
        if links.playlist:
            embed.add_field(
                name="\u200b",
                value=f"[Écouter la playlist]({links.playlist})",
                inline=False,
            )
        if links.new_playlist:
            embed.add_field(
                name="\u200b",
                value=f"[Écouter les récents]({links.new_playlist})",
                inline=True,
            )

    sign(embed, "moduleSpotify", settings["footer"] or None, icon_url=icon or None)
    embed.timestamp = interactions.Timestamp.fromdatetime(time)

    return embed, preview_file


async def embed_message_vote(
    keep=0,
    remove=0,
    menfou=0,
    users="",
    kind: Kind = "warning",
    description="",
    guild_id: str | int | None = None,
):
    """Build the keep/remove/menfou tally embed attached under a vote message."""
    embed = card("moduleSpotify", kind, description=description, author=False)
    embed.add_field(
        name="Conserver",
        value=f"{keep} vote{'s' if keep > 1 else ''}",
        inline=True,
    )
    embed.add_field(
        name="Supprimer",
        value=f"{remove} vote{'s' if remove > 1 else ''}",
        inline=True,
    )
    embed.add_field(
        name="Menfou",
        value=f"{menfou} vote{'s' if menfou > 1 else ''}",
        inline=True,
    )
    links = guild_links(guild_id)
    embed.add_field(name="\u200b", value=f"Votes de {', '.join(users)}")
    if links.dashboard:
        embed.add_field(name="\u200b", value=f"{DASHBOARD_LABEL} : {links.dashboard}")
    sign(embed, "moduleSpotify", "Nettoyeur de playlist", icon_url=links.icon or None)
    embed.timestamp = interactions.utils.timestamp_converter(clock.now())
    return embed


async def embed_message_vote_add(
    yes=0,
    no=0,
    users="",
    kind: Kind = "warning",
    description="",
    guild_id: str | int | None = None,
):
    """Build the yes/no tally embed attached under an add-with-vote message."""
    embed = card("moduleSpotify", kind, description=description, author=False)
    embed.add_field(
        name="Ajouter",
        value=f"{yes} vote{'s' if yes > 1 else ''}",
        inline=True,
    )
    embed.add_field(
        name="Ne pas ajouter",
        value=f"{no} vote{'s' if no > 1 else ''}",
        inline=True,
    )
    embed.add_field(name="\u200b", value=f"Votes de {', '.join(users)}")
    sign(embed, "moduleSpotify", icon_url=guild_links(guild_id).icon or None)
    embed.timestamp = interactions.utils.timestamp_converter(clock.now())
    return embed
