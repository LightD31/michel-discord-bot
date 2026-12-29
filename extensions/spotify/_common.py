"""The Spotify extension's settings, its state per server, and what its modules share.

Kept separate from ``__init__.py`` so the modules can import from here without an
import cycle through the package root. The songs' embeds are in ``_embeds.py``.
"""

import asyncio
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Literal

import interactions
import spotipy

from features.spotify import SpotifyRepository, VoteCooldown
from features.spotify import search as track_search
from features.spotify.listen import spotify_playlist_link
from features.spotify.votes import tally_add_votes
from src.core import clock
from src.core import logging as logutil
from src.core.config import ModuleConfig, config_store, global_config, load_discord2name
from src.core.default_urls import DEEZER_API, DEEZER_GATEWAY
from src.core.errors import ConfigError
from src.discord_ext.look import card_v2
from src.integrations.spotify import (
    SPOTIFY_ERRORS,
    SPOTIFY_UNAVAILABLE,
    SpotifyClient,
    SpotifyLimited,
    SpotifyNotConnected,
    is_connected,
    is_spotify_outage,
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
    register_section,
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


@register_section("deezer")
class DeezerSection(SchemaBase):
    """Deezer's addresses, the same for every server."""

    __label__ = "Deezer (adresses)"
    __icon__ = "🎧"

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
    voteStreakEnabled: bool = ui(
        "Série du serveur",
        "boolean",
        default=False,
        description=(
            "Sous le vote du jour, le nombre de votes d'affilée bouclés dès le premier soir, "
            "et le record. Un vote prolongé remet la série à zéro."
        ),
    )
    voteMemberStreakEnabled: bool = ui(
        "Série de chaque membre",
        "boolean",
        default=False,
        description=(
            "Dans la réponse privée à son vote, chaque membre voit sa série de votes d'affilée. "
            "Quand un vote est prolongé, seuls les membres qui avaient voté le premier jour "
            "gardent leur série."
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
            "sous « Copies de la playlist ». Une chanson ajoutée là-bas ne rejoint pas la playlist. "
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
        # Google's address is the bot's (global): no admin of this server can re-point it.
        sent_to=("youtubeClientId", "youtube.googleTokenUrl"),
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
            "ajoutée là-bas ne rejoint pas la playlist. "
            "Deezer ne crée plus d'applications pour son API : la copie passe "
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
        sent_to=("deezer.deezerGatewayUrl",),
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


# Discord drops an autocomplete answer after 3 s: with the pause before it, a
# search has a little less.
AUTOCOMPLETE_TIMEOUT_SECONDS = 2.2
# Discord asks as a member types: only what they stop on is searched.
TYPING_PAUSE_SECONDS = 0.3

recent_searches = track_search.RecentSearches()
# Who is typing (server, member) → what their last request waits with.
_typing: dict[tuple[str, str], object] = {}


async def _still_typing(guild_id: str, user_id: str) -> bool:
    """Wait for a pause; whether the member typed something else meanwhile."""
    who, mine = (guild_id, user_id), object()
    _typing[who] = mine
    await asyncio.sleep(TYPING_PAUSE_SECONDS)
    if _typing.get(who) is not mine:
        return True
    del _typing[who]
    return False


async def autocomplete_track_choices(
    guild_id: str, typed: str | None, user_id: str
) -> list[dict[str, str | int | float]]:
    """Choices for a song picker; a slow or failing Spotify yields a message, not an error.

    Every search counts towards the limit of the server's Spotify app, which can
    close it for hours: none for a few letters, one overtaken by the next, or one
    already answered.
    """
    # Whatever comes next, the member's earlier request is overtaken.
    _typing.pop((guild_id, user_id), None)
    query = track_search.clean_query(typed)
    if not query:
        return track_search.placeholder(track_search.PROMPT)
    if len(query) < track_search.MIN_QUERY:
        return track_search.placeholder(track_search.TOO_SHORT)
    known = recent_searches.search(guild_id, query)
    if known is not None:
        return track_search.track_choices(known)
    if await _still_typing(guild_id, user_id):
        return []  # Discord shows the answer to the last request only
    try:
        result = await asyncio.wait_for(
            spotify_for(guild_id).search(query, limit=10, type="track", market="FR"),
            timeout=AUTOCOMPLETE_TIMEOUT_SECONDS,
        )
    except SpotifyNotConnected:
        return track_search.placeholder(track_search.NOT_CONNECTED)
    except SpotifyLimited as e:  # logged when it started
        until = clock.now() + timedelta(seconds=e.retry_in)
        at = until.astimezone(clock.LOCAL_TZ).strftime("%H:%M")
        return track_search.placeholder(track_search.limited(at))
    except SEARCH_ERRORS as e:
        logger.warning("Spotify search failed for autocomplete: %s", e)
        return track_search.placeholder(track_search.UNAVAILABLE)
    items = result["tracks"]["items"]
    recent_searches.add(guild_id, query, items)
    return track_search.track_choices(items)


def song_url(song: dict[str, Any]) -> str:
    """Where to listen to *song*."""
    return f"https://open.spotify.com/track/{song['_id']}"


def stored_track(song: dict[str, Any]) -> dict[str, Any]:
    """What Spotify would say of *song*, from what the playlist keeps."""
    song_id = str(song.get("_id") or "")
    return {
        "id": song_id,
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
    if server.connected:
        try:
            track: dict[str, Any] = await server.spotify.track(song["_id"], market="FR")
            return track
        except SPOTIFY_UNAVAILABLE as e:
            logger.info("Spotify ne décrit pas %s : %s", song["_id"], e)
    return stored_track(song)


async def find_song(
    server: "ServerData", picked: str, added_by: str
) -> tuple[dict[str, Any], dict[str, Any]] | None:
    """``(song, track)`` for what a member picked; ``None`` when there is no such song.

    A song the playlist has under another id (Spotify gives France its own) gets that one.
    One picked from the choices was described by the search: Spotify isn't asked again.
    """
    track = recent_searches.track(server.guild_id, picked)
    if track is None:
        try:
            track = await server.spotify.track(picked, market="FR")
        except spotipy.SpotifyException as e:
            if is_spotify_outage(e):  # it didn't say the song doesn't exist
                raise
            return None
    song = spotifymongoformat(track, added_by, spotify2discord=server.spotify2discord)
    known = await server.repo.song_known_as(song["_id"])
    if known is not None:
        song["_id"] = known["_id"]
    return song, track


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
        # The hourly sweep can wake a moment before the hour the vote closes at.
        return float(doc["deadline"]) <= clock.fired_for().timestamp()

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
        # The reminders as MongoDB holds them, so a save writes only what changed,
        # and one save at a time: each starts from what the one before it wrote.
        self.stored_reminders: dict[str, list[int]] = {}
        self.reminders_lock = asyncio.Lock()

        self.vote_manager = VoteManager(self.repo, guild_id)
        # One reading of the Spotify playlist at a time: two would both put a song there.
        self.sync_lock = asyncio.Lock()
        # The last reading that found nothing to do: which playlist, its songs, when.
        self.in_step: tuple[str, str, datetime] | None = None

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
    def shows_streak(self) -> bool:
        """Whether the vote shows the server's streak (``voteStreakEnabled``)."""
        return self._config.get("voteStreakEnabled") is True

    @property
    def shows_member_streaks(self) -> bool:
        """Whether a voter sees their own streak (``voteMemberStreakEnabled``)."""
        return self._config.get("voteMemberStreakEnabled") is True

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


def is_active(server: ServerData) -> bool:
    """Whether the module is still on in *server*, read live."""
    return SPOTIFY.enabled(server.guild_id)


def active_servers() -> Iterator[ServerData]:
    """The servers a task works for: loaded, and whose module is still on.

    ``SERVERS`` keeps a server whose settings are gone (its data deleted 30 days
    after the bot left it) until the extension reloads: a task writing for it
    would create its database again. Each is checked when its turn comes, for a
    server deleted while the task works for the ones before it.
    """
    for server in list(SERVERS.values()):
        if is_active(server):
            yield server
