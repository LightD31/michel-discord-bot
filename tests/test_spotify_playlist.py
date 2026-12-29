"""The server's playlist is the bot's own: the commands, and what Spotify adds to it."""

import asyncio
import importlib
import sys
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
import requests
import spotipy
from discord_fakes import FakeBot, FakeChannel, FakeCtx, FakeGuild, FakeMember, run
from interactions import Permissions
from spotify_fakes import MemoryPlaylist

from features.spotify.songs import added_time, credit, in_order, targets_on
from src.discord_ext.mentions import NO_PINGS
from src.integrations.spotify import SpotifyLimited

ADDER, OTHER = 108967780224614401, 108967780224614402
OLD = datetime(2026, 1, 1, tzinfo=UTC)


def song(song_id, name="Formidable", artist="Stromae", **fields):
    return {
        "_id": song_id,
        "name": name,
        "artists": [artist],
        "album": "Album",
        "duration_ms": 213000,
        "added_by": str(ADDER),
        "added_at": OLD,
        **fields,
    }


def spotify_track(track_id, name="Formidable", artist="Stromae", isrc=None):
    return {
        "id": track_id,
        "name": name,
        "artists": [{"name": artist, "external_urls": {"spotify": "https://a"}}],
        "album": {"name": "Album", "images": [{"url": "https://cover"}], "external_urls": {}},
        "duration_ms": 213000,
        "external_urls": {"spotify": f"https://open.spotify.com/track/{track_id}"},
        "external_ids": {"isrc": isrc} if isrc else {},
    }


class Spotify:
    """A Spotify account with one playlist and a catalogue."""

    def __init__(self, *present, catalogue=()):
        self.catalogue = {t["id"]: t for t in catalogue}
        self.rows = [self.row(t) for t in present]
        self.down = False
        self.french: dict[str, str] = {}  # the ids Spotify replaces for France

    def row(self, track_id, added_at="2026-01-01T00:00:00Z", by="spotify-user"):
        track = self.catalogue.setdefault(track_id, spotify_track(track_id, name=track_id))
        return {"added_at": added_at, "added_by": {"id": by}, "track": track}

    @property
    def ids(self):
        return [r["track"]["id"] for r in self.rows]

    def _up(self):
        if self.down:
            raise requests.exceptions.ConnectionError("down")

    async def playlist(self, playlist_id, fields):
        self._up()
        return {"snapshot_id": ",".join(self.ids)}

    async def playlist_tracks(self, playlist_id, limit, offset, market):
        self._up()
        return {"items": [self.in_france(r) for r in self.rows], "next": None}

    def in_france(self, row):
        track = row["track"]
        french = self.french.get(track["id"])
        if french is None:
            return row
        return {**row, "track": {**track, "id": french, "linked_from": {"id": track["id"]}}}

    async def playlist_add_items(self, playlist_id, ids, position=None):
        self._up()
        self.rows += [self.row(i, datetime.now(UTC).isoformat()) for i in ids]

    async def playlist_remove_all_occurrences_of_items(self, playlist_id, ids):
        self.rows = [r for r in self.rows if r["track"]["id"] not in ids]

    async def playlist_replace_items(self, playlist_id, ids):
        self.replaced = (playlist_id, ids)

    async def track(self, track_id, market=None):
        self._up()
        track = self.catalogue.get(track_id.removeprefix("spotify:track:"))
        if track is None:
            raise spotipy.SpotifyException(404, -1, "unknown")
        return track

    async def search(self, query, limit, type, market):  # noqa: A002
        self._up()
        return {"tracks": {"items": list(self.catalogue.values())}}


@pytest.fixture
def world(store_config, monkeypatch):
    """One server, its channel, the extension and a Spotify account."""
    settings = {"enabled": True, "spotifyChannelId": "10", "spotifyPlaylistId": "pl"}
    store_config({"config": {}, "servers": {"1": {"moduleSpotify": settings}}})
    for name in [m for m in sys.modules if m.startswith("extensions.spotify")]:
        del sys.modules[name]
    package = importlib.import_module("extensions.spotify")
    common = importlib.import_module("extensions.spotify._common")

    async def no_preview(track_id):
        return None, None

    embeds = importlib.import_module("extensions.spotify._embeds")
    monkeypatch.setattr(embeds, "fetch_audio_preview", no_preview)
    guild = FakeGuild()
    channel = guild.add_channel(FakeChannel(10))
    ext = object.__new__(package.SpotifyExtension)
    ext.bot = FakeBot(guild)
    server = common.SERVERS["1"]
    server.loaded = True

    def setup(*songs, spotify=None, connected=True):
        server.repo = MemoryPlaylist(*songs)
        kind = type(server)
        monkeypatch.setattr(kind, "connected", property(lambda self: connected))
        monkeypatch.setattr(kind, "spotify", property(lambda self: spotify))
        return server.repo

    yield SimpleNamespace(ext=ext, server=server, channel=channel, setup=setup, common=common)
    for name in [m for m in sys.modules if m.startswith("extensions.spotify")]:
        del sys.modules[name]


def ctx(world, uid=ADDER, permissions=Permissions.NONE, channel=None):
    member = FakeMember(uid, "membre", permissions=permissions)
    member.avatar = SimpleNamespace(url="https://avatar")
    context = FakeCtx(member, channel or world.channel, bot=world.ext.bot)
    context.author_id = uid
    return context


async def sync(world):
    await world.ext._check_playlist_changes_for_server(world.server)


# --- Songs ------------------------------------------------------------------------------


def test_a_song_is_its_spotify_track_and_its_match_elsewhere():
    matches = {"abc": {"target_id": "v"}, "def": {"target_id": None}}
    assert targets_on("spotify", ["abc"], {}) == {"abc": "abc"}
    assert targets_on("youtube", ["abc", "def", "new"], matches) == {
        "abc": "v",
        "def": None,
        "new": None,
    }


def test_the_order_mixes_dates_and_spotifys_text():
    late = {"_id": "b", "added_at": "2026-03-01T00:00:00Z"}
    early = {"_id": "a", "added_at": OLD}
    assert in_order([late, early, {"_id": "none"}]) == [{"_id": "none"}, early, late]
    assert added_time(late) == datetime(2026, 3, 1, tzinfo=UTC)


def test_who_added_a_song():
    assert credit(str(ADDER)) == f"<@{ADDER}>"
    assert credit("a-spotify-user") == "quelqu'un"


# --- Spotify follows the playlist ----------------------------------------------------------


async def test_a_song_deleted_on_spotify_is_put_back_and_said_once(world):
    spotify = Spotify("a", "b")
    world.setup(song("a", "Alpha"), song("b", "Bravo"), spotify=spotify)
    await sync(world)
    spotify.rows.pop(0)
    await sync(world)
    await sync(world)
    assert sorted(spotify.ids) == ["a", "b"]
    [text] = world.channel.texts
    assert "**Alpha**" in text and "/musique retirer" in text


async def test_a_song_added_on_spotify_joins_the_playlist(world):
    spotify = Spotify("a")
    repo = world.setup(song("a"), spotify=spotify)
    await sync(world)
    spotify.rows.append(spotify.row("new", "2026-12-19T10:00:00Z"))
    await sync(world)
    assert repo.songs["new"]["added_by"] == "spotify-user"
    assert repo.songs["a"]["image"] == "https://cover"  # learnt from the listing
    assert "https://open.spotify.com/track/new" in world.channel.texts[0]
    await sync(world)
    assert len(world.channel.sent) == 1


class RefusesAdds(Spotify):
    """Spotify accepts the removals, then limits the bot before it adds anything."""

    refusing = True

    async def playlist_add_items(self, playlist_id, ids, position=None):
        if self.refusing:
            raise SpotifyLimited(datetime(2026, 1, 1, tzinfo=UTC))
        await super().playlist_add_items(playlist_id, ids, position)


async def test_a_new_song_added_twice_survives_a_failure_of_the_clean_up(world):
    """Only Spotify knew it: removed there before it joined the playlist, it was lost."""
    spotify = RefusesAdds("a", "b", "b")
    repo = world.setup(song("a"), spotify=spotify)
    check = world.ext._check_playlist_changes_for_server
    for _ in range(3):
        await check(world.server)
    assert set(repo.songs) == {"a", "b"}

    spotify.refusing = False
    for _ in range(3):
        await check(world.server)
    assert sorted(spotify.ids) == ["a", "b"] and set(repo.songs) == {"a", "b"}


async def test_a_new_server_takes_its_spotify_playlist_in_one_line(world):
    repo = world.setup(spotify=Spotify("a", "b"))
    await sync(world)
    await sync(world)
    assert set(repo.songs) == {"a", "b"}
    assert world.channel.texts == ["📥 2 chansons importées de la playlist Spotify."]
    assert world.server.snapshot == {"length": 2, "duration": 426000}


async def test_another_spotify_playlist_is_imported_in_one_line(world):
    """Each of its songs was announced, with its card and its extract."""
    spotify = Spotify("a")
    repo = world.setup(song("a"), spotify=spotify)
    await sync(world)
    spotify.rows = [spotify.row(f"n{i}") for i in range(40)]  # another playlist, chosen by an admin
    repo.on("spotify").state["playlist_id"] = "the one before"
    await sync(world)
    assert len(repo.songs) == 41
    assert world.channel.texts == ["📥 40 chansons importées de la playlist Spotify."]
    # The day after, a song someone adds there is announced as ever.
    await sync(world)
    spotify.rows.append(spotify.row("new"))
    await sync(world)
    assert len(world.channel.sent) == 2 and "track/new" in world.channel.texts[1]


async def test_an_import_stopped_halfway_ends_in_one_line(world):
    repo = world.setup(spotify=Spotify(*(f"s{i}" for i in range(30))))
    add, stopped = repo.add_playlist_item, RuntimeError("the bot restarts")

    async def stops_at_the_eleventh(item):
        if len(repo.songs) == 10:
            raise stopped
        return await add(item)

    repo.add_playlist_item = stops_at_the_eleventh
    with pytest.raises(RuntimeError):
        await sync(world)
    repo.add_playlist_item = add
    await sync(world)
    assert len(repo.songs) == 30
    assert world.channel.texts == ["📥 20 chansons importées de la playlist Spotify."]


async def test_a_title_pings_nobody_when_its_song_is_put_back(world):
    spotify = Spotify("a", "b")
    world.setup(song("a", "@everyone"), song("b"), spotify=spotify)
    await sync(world)
    spotify.rows.pop(0)
    await sync(world)
    [message] = world.channel.sent
    assert "@everyone" in message.content
    assert message.sent_with["allowed_mentions"] is NO_PINGS


async def test_spotify_down_changes_nothing_else(world):
    spotify = Spotify("a")
    spotify.down = True
    repo = world.setup(song("a"), spotify=spotify)
    await sync(world)
    assert repo.errors[0][0] == "spotify" and world.server.snapshot["length"] == 1


async def test_a_limit_is_kept_for_the_dashboard_without_an_error_each_minute(world, caplog):
    spotify = Spotify("a")
    repo = world.setup(song("a"), spotify=spotify)

    async def limited(playlist_id, fields):
        raise SpotifyLimited(120)

    spotify.playlist = limited
    await sync(world)
    await sync(world)
    assert "Spotify limite" in repo.errors[0][1]
    assert [r for r in caplog.records if r.levelname == "ERROR"] == []


@pytest.mark.parametrize(
    "error", [SpotifyLimited(120), spotipy.SpotifyException(503, -1, "unavailable")]
)
async def test_a_song_spotify_cant_look_up_isnt_said_not_to_exist(world, error):
    spotify = Spotify()

    async def failing(track_id, market=None):
        raise error

    spotify.track = failing
    world.setup(spotify=spotify)
    context = ctx(world)
    with pytest.raises(type(error)):  # answered by extensions/errors.py
        await run(world.ext.addsong, world.ext, context, song="spotify:track:new")
    assert context.replies == []


@pytest.mark.parametrize("command", ["addsong", "addwithvote"])
async def test_a_picked_song_isnt_looked_up_again(world, command):
    """A 429 on that look-up refused it, though the search had just described it."""
    repo = world.setup(spotify=Spotify())  # its catalogue doesn't have it
    repo.playlist_track_ids = lambda: asyncio.sleep(0, [])
    polls = {}

    async def open_poll(song_id, poll):
        polls[song_id] = poll

    world.server.vote_manager = SimpleNamespace(
        load_data=lambda: asyncio.sleep(0, {}), open_poll=open_poll
    )
    world.common.recent_searches.add("1", "formidable", [spotify_track("new", isrc="FR1")])
    context = ctx(world)
    await run(getattr(world.ext, command), world.ext, context, song="spotify:track:new")
    added = repo.songs["new"] if command == "addsong" else polls["new"]["song"]
    assert added["name"] == "Formidable" and added["isrc"] == "FR1"


async def test_a_playlist_in_step_is_read_every_five_minutes(world, monkeypatch):
    spotify = Spotify("a")
    repo = world.setup(song("a"), spotify=spotify)
    now, asked = datetime(2026, 12, 29, 12, tzinfo=UTC), []
    playlist_module = sys.modules["extensions.spotify.playlist"]
    monkeypatch.setattr(playlist_module.clock, "now", lambda: now)
    read = spotify.playlist

    async def counted(playlist_id, fields):
        asked.append(now)
        return await read(playlist_id, fields)

    spotify.playlist = counted

    async def minutes(count):
        nonlocal now
        asked.clear()
        for _ in range(count):
            now += timedelta(minutes=1)
            await sync(world)
        return len(asked)

    await minutes(2)  # the first reading, then nothing to do
    assert await minutes(10) == 2
    # A song from Discord goes at once, whenever the last reading was.
    await minutes(1)
    await repo.add_playlist_item(song("b"))
    await minutes(1)
    assert sorted(spotify.ids) == ["a", "b"]
    # One added on Spotify is seen within five minutes.
    await minutes(2)
    spotify.rows.append(spotify.row("new"))
    await minutes(5)
    assert "new" in repo.songs


async def test_the_decouvertes_come_from_the_playlist(world, monkeypatch):
    spotify = Spotify()
    world.setup(
        song("old", artist="A"),
        song("new", artist="A", added_at="2026-12-01T00:00:00Z"),
        song("other", artist="C"),
        spotify=spotify,
    )
    monkeypatch.setattr(type(world.server), "new_playlist_id", property(lambda self: "npl"))
    await world.ext._new_titles_playlist_for_server(world.server)
    assert spotify.replaced == ("npl", ["new", "other"])


# --- The commands ----------------------------------------------------------------------------


async def test_an_added_song_reaches_spotify_at_the_next_run(world):
    spotify = Spotify(catalogue=[spotify_track("new")])
    repo = world.setup(song("a", "Alpha"), spotify=spotify)
    context = ctx(world)
    await run(world.ext.addsong, world.ext, context, song="spotify:track:new")
    assert repo.songs["new"]["added_by"] == str(ADDER) and len(context.replies) == 1
    await sync(world)
    assert sorted(spotify.ids) == ["a", "new"] and world.channel.sent == []
    context = ctx(world)
    await run(world.ext.addsong, world.ext, context, song="new")
    assert "déjà" in str(context.replies[0])


@pytest.mark.parametrize("command", ["addsong", "addwithvote"])
async def test_a_song_picked_by_its_french_id_is_already_there(world, command):
    """Searches give France's id; the playlist holds the one someone added on Spotify."""
    spotify = Spotify("own", catalogue=[spotify_track("fr")])
    spotify.french = {"own": "fr"}
    repo = world.setup(song("own"), spotify=spotify)
    repo.playlist_track_ids = lambda: asyncio.sleep(0, list(repo.songs))
    await sync(world)
    assert repo.songs["own"]["id_fr"] == "fr"
    if command == "addwithvote":
        world.server.vote_manager = SimpleNamespace(load_data=lambda: asyncio.sleep(0, {}))
    context = ctx(world)
    await run(getattr(world.ext, command), world.ext, context, song="fr")
    assert "déjà" in str(context.replies[0]) and set(repo.songs) == {"own"}

    spotify.french = {}  # Spotify has the same release everywhere again
    spotify.rows.append(spotify.row("b", "2026-12-19T10:00:00Z"))
    await sync(world)
    assert "id_fr" not in repo.songs["own"]


async def test_songs_come_from_spotify_only(world):
    """A Deezer track's id, or a YouTube video's, names no song."""
    repo = world.setup(song("a"), spotify=Spotify("a"))
    for picked in ("dz-7", "yt-dQw4w9WgXcQ", "https://www.deezer.com/track/7"):
        context = ctx(world)
        await run(world.ext.addsong, world.ext, context, song=picked)
        assert "n'existe pas" in str(context.replies[0])
    assert set(repo.songs) == {"a"}


@pytest.mark.parametrize(
    ("uid", "permissions", "removed"),
    [
        (ADDER, Permissions.NONE, True),
        (OTHER, Permissions.NONE, False),
        (OTHER, Permissions.MANAGE_MESSAGES, True),
    ],
)
async def test_retirer_is_for_who_added_the_song_and_the_moderation(
    world, uid, permissions, removed
):
    spotify = Spotify("a", "b")
    repo = world.setup(song("a"), song("b"), spotify=spotify)
    await sync(world)
    context = ctx(world, uid, permissions)
    await run(world.ext.removesong, world.ext, context, song_id="a")
    assert ("a" not in repo.songs) == removed
    if not removed:
        assert "modération" in str(context.replies[0])
    await sync(world)
    assert ("a" not in spotify.ids) == removed and world.channel.sent == []


async def test_retirer_refuses_what_it_cant_remove(world):
    repo = world.setup(song("a"))
    world.server.vote_infos = {"track_id": "a"}
    context = ctx(world)
    await run(world.ext.removesong, world.ext, context, song_id="a")
    assert "au vote" in str(context.replies[0]) and "a" in repo.songs
    context = ctx(world)
    await run(world.ext.removesong, world.ext, context, song_id="error")
    assert "pas dans la playlist" in str(context.replies[0])
    elsewhere = FakeChannel(11, guild=world.channel.guild)
    context = ctx(world, channel=elsewhere)
    await run(world.ext.removesong, world.ext, context, song_id="a")
    assert "<#10>" in str(context.replies[0]) and "a" in repo.songs


async def test_the_info_of_a_song_stands_without_spotify(world):
    repo = world.setup(song("x", added_at="2026-01-01T00:00:00Z"), connected=False)
    repo.votes["gone"] = {"_id": "gone", "name": "Stromae - Papaoutai", "state": "supprimée"}
    context = ctx(world)
    await run(world.ext.songinfo, world.ext, context, song_id="x")
    fields = context.replies[0]["embeds"][0].fields
    assert "open.spotify.com/track/x" in fields[0].value
    assert f"<@{ADDER}>" in fields[3].value
    context = ctx(world)
    await run(world.ext.songinfo, world.ext, context, song_id="gone")
    assert "Papaoutai" in context.replies[0]["embeds"][0].fields[0].value
    context = ctx(world)
    await run(world.ext.songinfo, world.ext, context, song_id="error")
    assert "n'existe pas" in str(context.replies[0])
