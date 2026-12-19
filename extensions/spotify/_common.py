"""Shared state, constants, data classes, and embed builders for the Spotify extension.

Kept separate from ``__init__.py`` so submodules (``auth``, ``playlist``,
``votes``) can import from here without triggering an import cycle through the
package root.
"""

import asyncio
import io
import os
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import Any, Literal

import interactions
import spotipy

from features.spotify import SpotifyRepository, VoteCooldown
from features.spotify import search as track_search
from features.spotify.listen import spotify_playlist_link
from features.spotify.mirror import MirrorTrack
from features.spotify.mirror_targets import (
    FoundTrack,
    SpotifyTarget,
    deezer_track,
    search_title,
    track_link,
)
from features.spotify.songs import (
    DEEZER,
    SERVICE_NAMES,
    YOUTUBE,
    credit,
    native_target,
    song_id_from,
)
from features.spotify.songs import SPOTIFY as ON_SPOTIFY
from features.spotify.votes import tally_add_votes
from src.core import clock
from src.core import logging as logutil
from src.core.config import ModuleConfig, config_store, global_config, load_discord2name
from src.core.default_urls import DEEZER_API, DEEZER_GATEWAY, GOOGLE_AUTH, GOOGLE_TOKEN, YOUTUBE_API
from src.core.errors import ConfigError, IntegrationError, is_expected_failure
from src.core.http import http_client
from src.discord_ext.look import Kind, card, card_v2, sign
from src.integrations import deezer
from src.integrations.spotify import (
    SPOTIFY_ERRORS,
    SPOTIFY_UNAVAILABLE,
    SpotifyClient,
    SpotifyNotConnected,
    cover_url,
    is_connected,
    spotify_for,
    spotifymongoformat,
)
from src.webui.public_links import (
    PUBLIC_FLAG,
    ensure_public_token,
    public_dashboard_url,
    public_token,
)
from src.webui.schemas import (
    ModuleHelp,
    SchemaBase,
    enabled_field,
    register_module,
    secret_field,
    ui,
)

logger = logutil.init_logger(__name__)

# What a track search for an autocomplete can raise: it answers a message instead.
SEARCH_ERRORS: tuple[type[Exception], ...] = (TimeoutError, *SPOTIFY_ERRORS)


# Who sees the YouTube copy (``youtubePrivacy``), as YouTube names it.
YOUTUBE_PRIVACY = {
    "public": "Publique",
    "unlisted": "Non répertoriée (avec le lien)",
    "private": "Privée",
}


@register_module("moduleSpotify")
class SpotifyConfig(SchemaBase):
    __label__ = "Spotify"
    __description__ = "Suivi des écoutes Spotify et playlists collaboratives."
    __icon__ = "🎵"
    __category__ = "Médias & Streaming"
    __help__ = ModuleHelp(
        "La playlist du serveur : ajoute tes titres, et chaque jour on vote pour garder ou retirer une chanson.",
        ("/musique ajouter", "/musique proposer", "/musique info"),
        "Chaque jour, un vote sur une chanson de la playlist, et le récapitulatif des ajouts.",
    )

    enabled: bool = enabled_field()
    spotifyClientId: str | None = ui(
        "Client ID de l'application Spotify",
        "string",
        description=(
            "L'application du serveur, créée dans le tableau de bord développeur de "
            "Spotify. Ensuite, connecte le compte qui gère la playlist sous « Compte Spotify »."
        ),
    )
    spotifyClientSecret: str | None = secret_field(
        "Client Secret de l'application Spotify", sent_to=("spotifyClientId",)
    )
    voteEnabled: bool = ui(
        "Vote quotidien",
        "boolean",
        default=False,
        description=(
            "Chaque jour à 20 h, un vote pour garder ou retirer une chanson de la playlist, "
            "et les rappels qui vont avec. Éteint, le vote en cours va à son terme et aucun "
            "autre ne s'ouvre ; `/musique proposer` n'en dépend pas."
        ),
    )
    voteReminderEveryDays: int = ui(
        "Rappel si pas assez de votes (jours)",
        "number",
        ge=0,
        le=365,
        default=0,
        description=(
            "Quand la chanson du jour n'a pas assez de votes et que le vote est "
            "prolongé, publier un rappel dans le salon tous les X jours de "
            "prolongation. 0 = désactivé."
        ),
    )
    voteReminderRoleId: str | None = ui(
        "Rôle à mentionner dans le rappel",
        "role",
        description="Rôle mentionné dans le rappel de vote. Vide = aucune mention de rôle.",
        role_use="mention",
    )
    spotifyChannelId: str = ui(
        "Salon notifications",
        "channel",
        required=True,
        description="Salon pour les notifications d'écoute.",
    )
    spotifyPlaylistId: str | None = ui(
        "Playlist Spotify",
        "string",
        description=(
            "ID de la playlist Spotify où le bot tient la playlist du serveur. Ce qu'on y "
            "ajoute rejoint la playlist ; ce qu'on y supprime est remis : une chanson part "
            "par le vote quotidien ou `/musique retirer`."
        ),
    )
    spotifyNewPlaylistId: str | None = ui(
        "Playlist découvertes", "string", description="ID de la playlist de découvertes."
    )
    spotifyRecapChannelId: str | None = ui(
        "Salon message récap",
        "channel",
        description="Salon où le message de récap est publié (créé automatiquement).",
    )
    spotifyRecapPinMessage: bool = ui(
        "Épingler le message récap",
        "boolean",
        default=False,
        description="Épingler automatiquement le message de récap de la playlist.",
    )
    publicDashboard: bool = ui(
        "Dashboard public",
        "boolean",
        default=False,
        description=(
            "Publier une page accessible sans connexion, via un lien secret (bouton "
            "« Page publique »), avec les liens de la playlist sur Spotify et sur ses "
            "copies YouTube Music et Deezer qui ne sont pas privées, puis les "
            "statistiques de la playlist et des votes."
        ),
    )
    spotifyIconUrl: str | None = ui(
        "Icône des embeds",
        "url",
        description="Icône affichée en pied des embeds Spotify. Vide = aucune icône.",
    )
    mirrorYoutube: bool = ui(
        "Copie sur YouTube",
        "boolean",
        default=False,
        description=(
            "Tenir la playlist sur YouTube (et donc YouTube Music), sur le compte connecté "
            "sous « Copies de la playlist ». Une chanson ajoutée là-bas rejoint la playlist. "
            "Le quota de YouTube permet environ 200 ajouts ou retraits par jour : une longue "
            "playlist est copiée en quelques jours."
        ),
    )
    youtubeClientId: str | None = ui(
        "Client ID Google",
        "string",
        description=(
            "Un identifiant client OAuth « Application Web » de la console Google Cloud, "
            "dans un projet où l'API YouTube Data v3 est activée. Publie l'écran de "
            "consentement (« En production ») : en test, Google déconnecte le compte "
            "au bout de 7 jours."
        ),
    )
    youtubeClientSecret: str | None = secret_field(
        "Code secret du client Google",
        sent_to=("youtubeClientId", "googleTokenUrl"),
    )
    googleAuthUrl: str | None = ui(
        "Page d'autorisation Google",
        "url",
        default=GOOGLE_AUTH,
        description="Vide = l'adresse officielle.",
    )
    googleTokenUrl: str | None = ui(
        "Point d'accès des jetons Google",
        "url",
        default=GOOGLE_TOKEN,
        description="Vide = l'adresse officielle.",
    )
    youtubeApiUrl: str | None = ui(
        "URL de l'API YouTube",
        "url",
        default=YOUTUBE_API,
        description="Base de l'API YouTube Data v3. Vide = l'adresse officielle.",
    )
    youtubePrivacy: Literal["public", "unlisted", "private"] = ui(
        "Visibilité de la copie YouTube",
        "choice",
        default="unlisted",
        choices=YOUTUBE_PRIVACY,
        description=(
            "Au moment où la playlist est créée. Privée, son lien n'est pas donné "
            "dans le message récap."
        ),
    )
    mirrorDeezer: bool = ui(
        "Copie sur Deezer",
        "boolean",
        default=False,
        description=(
            "Tenir la playlist sur le compte Deezer du cookie ci-dessous. Une chanson "
            "ajoutée là-bas rejoint la playlist. Deezer ne crée plus d'applications pour son API : la copie passe "
            "par l'API interne de son site, que Deezer peut changer à tout moment et que "
            "ses conditions d'utilisation ne prévoient pas."
        ),
    )
    deezerArl: str | None = secret_field(
        "Cookie arl Deezer",
        description=(
            "La valeur du cookie « arl » de deezer.com, connecté au compte qui tiendra la "
            "copie (outils de développement du navigateur, onglet Stockage). Il donne accès "
            "à tout le compte : utilise un compte dédié. Il expire au bout de quelques mois."
        ),
        sent_to=("deezerGatewayUrl",),
    )
    deezerGatewayUrl: str | None = ui(
        "Passerelle Deezer",
        "url",
        default=DEEZER_GATEWAY,
        description="Vide = l'adresse officielle.",
    )
    deezerApiUrl: str | None = ui(
        "API publique Deezer",
        "url",
        default=DEEZER_API,
        description="Pour trouver les titres, sans compte. Vide = l'adresse officielle.",
    )
    deezerPublic: bool = ui(
        "Copie Deezer publique",
        "boolean",
        default=True,
        description=(
            "Au moment où la playlist est créée. Privée, son lien n'est pas donné dans "
            "le message récap."
        ),
    )
    spotifyUsers: list[dict[str, str]] = ui(
        "Mapping Spotify → Discord",
        "spotifymap",
        description=(
            "Associe un ID Spotify à un membre Discord. "
            "Le prénom affiché vient du mapping « Discord → Prénoms ». "
            "Les titres déjà ajoutés depuis ce compte Spotify lui sont réattribués "
            "à l'enregistrement."
        ),
    )


SPOTIFY = ModuleConfig("moduleSpotify")

# ``devGuildId`` is optional. Left unset it is an empty string, which
# interactions.py rejects when it converts a command's scopes to snowflakes —
# and because that conversion happens at decoration time, an unset dev guild
# used to take the whole Spotify extension down at import with nothing but an
# ExtensionLoadException in the log. ``None`` here means "no dev guild", and
# the dev-only command is simply not registered.
DEV_GUILD = str(global_config().get("discord", {}).get("devGuildId") or "").strip() or None
COOLDOWN_TIME = 1
# Mongo-backed per-user cooldown shared by the daily poll's and the proposals'
# buttons. TTL indexes auto-expire entries.
vote_cooldown = VoteCooldown(COOLDOWN_TIME)
TOO_FAST = "Doucement : attends une seconde avant de voter à nouveau."


def has_legacy_ids(message: Any, legacy: Callable[[str], bool] | frozenset[str]) -> bool:
    """Whether a button of *message* has an id from before the prefixed ones (P48)."""
    match = legacy.__contains__ if isinstance(legacy, frozenset) else legacy
    return any(
        match(str(getattr(component, "custom_id", "") or ""))
        for row in getattr(message, "components", None) or []
        for component in getattr(row, "components", None) or []
    )


# ``spotify_for(guild_id)`` (``src.integrations.spotify``) is the server's own
# account, every spotipy call on a worker thread — always
# ``await spotify_for(guild_id).<method>(...)``, never the synchronous client,
# which would block the event loop. A server connects its account from the
# module's page; until then a call raises ``SpotifyNotConnected``.


# Discord drops an autocomplete answer after 3 s: give Spotify a little less.
AUTOCOMPLETE_TIMEOUT_SECONDS = 2.5


async def autocomplete_track_choices(
    guild_id: str, query: str | None
) -> list[dict[str, str | int | float]]:
    """Choices for a song picker; a slow or failing search yields a message, not an error.

    Spotify's catalogue, or Deezer's (which needs no account) while the server
    has no Spotify account connected.
    """
    if not query:
        return track_search.placeholder(track_search.PROMPT)
    if not is_connected(guild_id):
        return await _deezer_choices(guild_id, query)
    try:
        result = await asyncio.wait_for(
            spotify_for(guild_id).search(query, limit=10, type="track", market="FR"),
            timeout=AUTOCOMPLETE_TIMEOUT_SECONDS,
        )
    except SpotifyNotConnected:  # it just ended the login
        return await _deezer_choices(guild_id, query)
    except SEARCH_ERRORS as e:
        logger.warning("Spotify search failed for autocomplete: %s", e)
        return track_search.placeholder(track_search.UNAVAILABLE)
    return track_search.track_choices(result["tracks"]["items"])


async def _deezer_choices(guild_id: str, query: str) -> list[dict[str, str | int | float]]:
    try:
        rows = await asyncio.wait_for(
            deezer.search_tracks(deezer.api_url(SPOTIFY.get(guild_id)), "", query),
            timeout=AUTOCOMPLETE_TIMEOUT_SECONDS,
        )
    except (TimeoutError, IntegrationError) as e:
        logger.warning("Deezer search failed for autocomplete: %s", e)
        return track_search.placeholder(track_search.DEEZER_UNAVAILABLE)
    return track_search.deezer_choices(rows)


def song_from(found: FoundTrack, service: str, added_by: str) -> dict[str, Any]:
    """The playlist's document for a song *service* has and Spotify doesn't."""
    track = found.track
    song = {
        "_id": song_id_from(service, track.spotify_id),
        "added_by": added_by,
        "added_at": clock.now(),
        "duration_ms": (track.duration_s or 0) * 1000,
        "name": track.name,
        "artists": list(track.artists),
        "album": found.album,
    }
    if track.isrc:
        song["isrc"] = track.isrc
    if found.image:
        song["image"] = found.image
    return song


def song_url(song: dict[str, Any]) -> str:
    """Where to listen to *song*: on the service its id names."""
    song_id = str(song.get("_id") or "")
    for service in (ON_SPOTIFY, YOUTUBE, DEEZER):
        target = native_target(service, song_id)
        if target:
            return track_link(service, target)
    return ""


def stored_track(song: dict[str, Any]) -> dict[str, Any]:
    """What Spotify would say of *song*, from what the playlist keeps."""
    song_id = str(song.get("_id") or "")
    return {
        "id": native_target(ON_SPOTIFY, song_id),
        "name": song.get("name") or song_id,
        "artists": [{"name": name} for name in song.get("artists") or () if name],
        "album": {
            "name": song.get("album") or "",
            "images": [{"url": song["image"]}] if song.get("image") else [],
        },
        "external_urls": {"spotify": song_url(song)},
    }


async def track_of(server: "ServerData", song: dict[str, Any]) -> dict[str, Any]:
    """*song* as Spotify describes it now; from the playlist without Spotify's answer."""
    spotify_id = native_target(ON_SPOTIFY, str(song["_id"]))
    if spotify_id and server.connected:
        try:
            track: dict[str, Any] = await server.spotify.track(spotify_id, market="FR")
            return track
        except SPOTIFY_UNAVAILABLE as e:
            logger.info("Spotify ne décrit pas %s : %s", spotify_id, e)
    return stored_track(song)


async def find_song(
    server: "ServerData", picked: str, added_by: str
) -> tuple[dict[str, Any], dict[str, Any]] | None:
    """``(song, track)`` for what a member picked; ``None`` when there is no such song.

    One picked from Deezer's results is taken from Spotify when it has it: the
    playlist then holds one song, whichever search found it.
    """
    deezer_id = native_target(DEEZER, picked)
    if deezer_id is not None:
        row = await deezer.track(deezer.api_url(SPOTIFY.get(server.guild_id)), deezer_id)
        if row is None:
            return None
        found = deezer_track(row)
        spotify_id = None
        if server.connected:
            try:
                spotify_id = await SpotifyTarget(server.spotify).find(found.track)
            except SPOTIFY_UNAVAILABLE as e:
                logger.info("Spotify n'a pas cherché %s : %s", picked, e)
        if spotify_id is None:
            song = song_from(found, DEEZER, added_by)
            return song, stored_track(song)
        picked = spotify_id
    try:
        track = await server.spotify.track(picked, market="FR")
    except spotipy.SpotifyException:
        return None
    return spotifymongoformat(track, added_by, spotify2discord=server.spotify2discord), track


def in_playlist(song: dict[str, Any], playlist: dict[str, dict[str, Any]]) -> dict[str, Any] | None:
    """The song of *playlist* that *song* is: the same id, or recording under another service's."""
    if song["_id"] in playlist:
        return playlist[song["_id"]]
    on_spotify = native_target(ON_SPOTIFY, song["_id"])
    for known in playlist.values():
        same = song.get("isrc") and known.get("isrc") == song["isrc"]
        # Two Spotify tracks of one recording (a single, an album) stay two songs.
        if same and not (on_spotify and native_target(ON_SPOTIFY, known["_id"])):
            return known
    return None


class EmbedType(Enum):
    ADD = "add"
    DELETE = "delete"
    VOTE = "vote"
    VOTE_WIN = "vote_win"
    VOTE_LOSE = "vote_lose"
    INFOS = "infos"
    VOTE_ADD = "vote_add"


class VoteManager:
    """Per-guild add-with-vote storage, persisted through :class:`SpotifyRepository`."""

    def __init__(self, repo: SpotifyRepository, guild_id: str):
        self.repo = repo
        self.guild_id = guild_id

    @property
    def discord2name(self) -> dict[str, Any]:
        return load_discord2name(self.guild_id)

    async def load_data(self):
        return await self.repo.load_addwithvote_data()

    async def open_poll(self, song_id, poll) -> bool:
        return await self.repo.open_addwithvote(song_id, poll)

    async def delete(self, song_id):
        await self.repo.delete_addwithvote(song_id)

    def count_votes(self, data, song):
        """``(yes, no, voters)`` of the add-with-vote poll on *song*."""
        return tally_add_votes(data[song]["votes"], self.discord2name)

    async def check_deadline(self, song_id):
        doc = await self.repo.get_addwithvote_doc(song_id)
        if doc is None:
            return True
        return float(doc["deadline"]) <= clock.now().timestamp()

    async def save_vote(self, author_id, vote, song):
        """Record (``vote=None``: withdraw) a vote; the updated poll, ``None`` once closed."""
        logger.info("%s voted %s to add %s", author_id, vote, song)
        return await self.repo.save_addwithvote_vote(author_id, vote, song)


@dataclass(frozen=True)
class SpotifyLinks:
    """Per-guild links shown in the Spotify embeds; an empty one isn't shown.

    The playlists' links are derived from their ids (P34); the dashboard link
    is the server's public page, when it publishes one: where to listen to the
    playlist, on Spotify and on its copies, and its votes.
    """

    dashboard: str = ""
    playlist: str = ""
    new_playlist: str = ""
    icon: str = ""

    @classmethod
    def from_config(cls, server_config: dict, public_dashboard: str = "") -> "SpotifyLinks":
        return cls(
            dashboard=public_dashboard,
            playlist=playlist_url(server_config.get("spotifyPlaylistId")),
            new_playlist=playlist_url(server_config.get("spotifyNewPlaylistId")),
            icon=str(server_config.get("spotifyIconUrl") or ""),
        )


# How the embeds and the recap name the public page: the playlist's links on
# every platform, and its votes.
DASHBOARD_LABEL = "Liens d'écoute et votes"


RECAP_TITLE = "La playlist du serveur"


def recap_card(
    length: int, duration: str, listen: list[tuple[str, str]], dashboard: str = ""
) -> interactions.ContainerComponent:
    """The recap: the playlist's size, where to listen to it, and how to add a song.

    *listen* is ``(platform, link)`` pairs, Spotify first; *dashboard* the
    public page's (short) link, when the server publishes it.
    """
    blocks = [f"**{length}** chanson{'s' if length > 1 else ''} pour **{duration}**"]
    if listen:
        blocks.append("🎧 Écouter sur " + " · ".join(f"[{name}]({url})" for name, url in listen))
    if dashboard:
        blocks.append(f"📊 [{DASHBOARD_LABEL}]({dashboard})")
    blocks.append("Pour ajouter une chanson : `/musique ajouter Titre et artiste de la chanson`")
    return card_v2("moduleSpotify", title=RECAP_TITLE, blocks=blocks)


def recap_buttons(
    listen: list[tuple[str, str]], dashboard: str = ""
) -> list[interactions.ActionRow]:
    """The recap's "Écouter" button: the public page, which has every platform, else Spotify."""
    url = dashboard or (listen[0][1] if listen else "")
    if not url:
        return []
    button = interactions.Button(
        style=interactions.ButtonStyle.LINK, label="Écouter", emoji="🎧", url=url
    )
    return [interactions.ActionRow(button)]


def playlist_url(playlist_id: object) -> str:
    """The listening link of a playlist, from its id; ``""`` without one."""
    return spotify_playlist_link(playlist_id)


def guild_links(guild_id: str | int | None) -> SpotifyLinks:
    """Return the configured links for *guild_id* (defaults when unknown)."""
    if guild_id is None:
        return SpotifyLinks()
    server = SERVERS.get(str(guild_id))
    return server.links if server else SpotifyLinks()


class ServerData:
    """One guild's Spotify state: its repository and what the votes keep in memory.

    The settings are read from the live config at each use (``SPOTIFY.get``),
    so a dashboard save applies without reloading the extension.
    """

    def __init__(self, guild_id: str):
        self.guild_id = guild_id

        self.repo = SpotifyRepository(guild_id)

        # Loaded from MongoDB on first use (``SpotifyExtension.ensure_state``).
        self.loaded = False
        self.vote_infos: dict[str, Any] = {}
        self.snapshot: dict[str, Any] = {}
        # When to remind (a Paris wall time) → who asked.
        self.reminders: dict[datetime, set[int]] = {}

        self.vote_manager = VoteManager(self.repo, guild_id)
        # One reading of the Spotify playlist at a time: two would both put a song there.
        self.sync_lock = asyncio.Lock()

    @property
    def _config(self) -> dict[str, Any]:
        return SPOTIFY.get(self.guild_id)

    @property
    def spotify(self) -> SpotifyClient:
        """The server's own Spotify account (P36)."""
        return spotify_for(self.guild_id)

    @property
    def connected(self) -> bool:
        """Whether the server has connected its account: a task skips it until then."""
        return is_connected(self.guild_id)

    @property
    def discord2name(self) -> dict[str, Any]:
        return load_discord2name(self.guild_id)

    @property
    def spotify2discord(self) -> dict[str, str]:
        mapping: dict[str, str] = {}
        users = self._config.get("spotifyUsers", [])
        for user in users if isinstance(users, list) else []:
            if isinstance(user, dict) and user.get("spotifyId") and user.get("discordId"):
                mapping[user["spotifyId"]] = user["discordId"]
        return mapping

    @property
    def daily_vote(self) -> bool:
        """Whether the server holds the daily keep-or-remove vote (``voteEnabled``)."""
        return self._config.get("voteEnabled") is True

    @property
    def channel_id(self) -> str | None:
        return self._config.get("spotifyChannelId")

    @property
    def playlist_id(self) -> str | None:
        return self._config.get("spotifyPlaylistId")

    @property
    def new_playlist_id(self) -> str | None:
        return self._config.get("spotifyNewPlaylistId")

    @property
    def recap_channel_id(self) -> str | None:
        return self._config.get("spotifyRecapChannelId")

    @property
    def recap_pin(self) -> bool:
        return bool(self._config.get("spotifyRecapPinMessage", False))

    @property
    def vote_reminder_every_days(self) -> int:
        try:
            return int(self._config.get("voteReminderEveryDays") or 0)
        except (TypeError, ValueError):
            return 0

    @property
    def vote_reminder_role_id(self) -> str:
        return str(self._config.get("voteReminderRoleId") or "")

    @property
    def links(self) -> SpotifyLinks:
        """The guild's links, the public page among them when it is published.

        Read at use time so a token rotated from the dashboard applies at once,
        and minted on first use when the public page is switched on, so the
        first embed can already link the page.
        """
        public_dashboard = ""
        if self._config.get(PUBLIC_FLAG):
            server = config_store.get().get("servers", {}).get(self.guild_id) or {}
            token = public_token(server)
            if not token:
                try:
                    token = ensure_public_token(self.guild_id)
                except ConfigError as e:
                    logger.warning(
                        "Public dashboard token unavailable for %s: %s", self.guild_id, e
                    )
            public_dashboard = public_dashboard_url(global_config(), token, "spotify")
        return SpotifyLinks.from_config(self._config, public_dashboard)


# Per-server state, keyed by stringified guild id: the guilds enabled at load
# (enabling the module in another guild reloads the extension).
SERVERS: dict[str, ServerData] = {
    guild_id: ServerData(guild_id) for guild_id in SPOTIFY.guild_ids()
}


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

    preview_url, preview_file = (
        await fetch_audio_preview(track["id"]) if track["id"] else (None, None)
    )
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
