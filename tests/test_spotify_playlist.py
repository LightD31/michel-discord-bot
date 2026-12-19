"""The server's playlist is the bot's own: the commands, and what each service adds to it."""

import importlib
import sys
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
import requests
import spotipy
from discord_fakes import FakeBot, FakeChannel, FakeCtx, FakeGuild, FakeMember, run
from interactions import Permissions
from spotify_fakes import MemoryPlaylist

from features.spotify.mirror import MirrorTrack, PresentItem
from features.spotify.mirror_targets import FoundTrack
from features.spotify.songs import added_time, credit, in_order, native_target, targets_on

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

    async def playlist_tracks(self, playlist_id, limit, offset):
        self._up()
        return {"items": list(self.rows), "next": None}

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

    monkeypatch.setattr(common, "fetch_audio_preview", no_preview)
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


def test_a_songs_id_says_where_it_was_found():
    assert native_target("spotify", "abc") == "abc" and native_target("youtube", "abc") is None
    assert native_target("youtube", "yt-a_-b") == "a_-b" and native_target("deezer", "dz-1") == "1"
    assert native_target("spotify", "yt-abc") is None
    matches = {"abc": {"target_id": "v"}, "dz-1": {"target_id": None}}
    assert targets_on("youtube", ["abc", "dz-1", "yt-x"], matches) == {
        "abc": "v",
        "dz-1": None,
        "yt-x": "x",
    }


def test_the_order_mixes_dates_and_spotifys_text():
    late = {"_id": "b", "added_at": "2026-03-01T00:00:00Z"}
    early = {"_id": "a", "added_at": OLD}
    assert in_order([late, early, {"_id": "none"}]) == [{"_id": "none"}, early, late]
    assert added_time(late) == datetime(2026, 3, 1, tzinfo=UTC)


def test_who_added_a_song():
    assert credit(str(ADDER)) == f"<@{ADDER}>"
    assert credit("youtube") == "quelqu'un sur YouTube"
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


async def test_a_new_server_takes_its_spotify_playlist_in_silence(world):
    repo = world.setup(spotify=Spotify("a", "b"))
    await sync(world)
    assert set(repo.songs) == {"a", "b"} and world.channel.sent == []
    assert world.server.snapshot == {"length": 2, "duration": 426000}


async def test_the_version_spotify_has_becomes_the_songs_match(world):
    """In the playlist from Deezer already, then added by someone on Spotify."""
    spotify = Spotify(catalogue=[spotify_track("sp", isrc="FRUM70902424")])
    repo = world.setup(song("dz-1", isrc="FRUM70902424"), spotify=spotify)
    repo.on("spotify").matches["dz-1"] = {"target_id": None, "manual": True}
    spotify.rows.append(spotify.row("sp"))
    await sync(world)
    assert set(repo.songs) == {"dz-1"}
    assert repo.on("spotify").matches["dz-1"]["target_id"] == "sp"
    await sync(world)
    assert spotify.ids == ["sp"] and world.channel.sent == []


async def test_spotify_down_changes_nothing_else(world):
    spotify = Spotify("a")
    spotify.down = True
    repo = world.setup(song("a"), spotify=spotify)
    await sync(world)
    assert repo.errors[0][0] == "spotify" and world.server.snapshot["length"] == 1


async def test_the_decouvertes_come_from_the_playlist(world, monkeypatch):
    spotify = Spotify()
    world.setup(
        song("old", artist="A"),
        song("new", artist="A", added_at="2026-12-01T00:00:00Z"),
        song("yt-x", artist="B", added_at="2026-12-02T00:00:00Z"),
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


async def test_without_spotify_a_song_comes_from_deezer(world, monkeypatch):
    async def track(api, track_id):
        return {
            "id": int(track_id),
            "title": "Formidable",
            "artist": {"name": "Stromae"},
            "duration": 213,
            "isrc": "FRUM70902424",
            "album": {"title": "Racine carrée", "cover_big": "https://c"},
        }

    monkeypatch.setattr(world.common.deezer, "track", track)
    repo = world.setup(connected=False)
    context = ctx(world)
    await run(world.ext.addsong, world.ext, context, song="dz-7")
    added = repo.songs["dz-7"]
    assert (added["isrc"], added["image"]) == ("FRUM70902424", "https://c")
    embed = context.replies[0]["embeds"][0]
    assert "https://www.deezer.com/track/7" in embed.fields[0].value
    # Connected again, the same song is one song, under Spotify's id or not.
    spotify = Spotify(catalogue=[spotify_track("sp", isrc="FRUM70902424")])
    repo = world.setup(song("sp"), spotify=spotify)
    await run(world.ext.addsong, world.ext, ctx(world), song="dz-7")
    assert set(repo.songs) == {"sp"}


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
    repo = world.setup(song("yt-x", added_at="2026-01-01T00:00:00Z"), connected=False)
    repo.votes["gone"] = {"_id": "gone", "name": "Stromae - Papaoutai", "state": "supprimée"}
    context = ctx(world)
    await run(world.ext.songinfo, world.ext, context, song_id="yt-x")
    fields = context.replies[0]["embeds"][0].fields
    assert "music.youtube.com/watch?v=x" in fields[0].value
    assert f"<@{ADDER}>" in fields[3].value
    context = ctx(world)
    await run(world.ext.songinfo, world.ext, context, song_id="gone")
    assert "Papaoutai" in context.replies[0]["embeds"][0].fields[0].value
    context = ctx(world)
    await run(world.ext.songinfo, world.ext, context, song_id="error")
    assert "n'existe pas" in str(context.replies[0])


# --- What someone adds on YouTube or Deezer ---------------------------------------------------


class Copy:
    service = "youtube"

    def __init__(self, **found):
        self.found = found

    async def describe(self, target_ids):
        return {t: self.found[t] for t in target_ids if t in self.found}


def video(target, name, artist="Stromae"):
    return FoundTrack(MirrorTrack(target, name, (artist,), 250), video=True)


async def take_in(world, copy, *targets, at=OLD):
    items = [PresentItem(f"i-{t}", t, at) for t in targets]
    await world.ext._import_new(world.server, copy, items)


async def test_an_added_video_joins_under_spotifys_id_or_its_own(world):
    spotify = Spotify(catalogue=[spotify_track("sp", "Formidable")])
    repo = world.setup(song("a", "Alpha"), spotify=spotify)
    copy = Copy(v1=video("v1", "Formidable"), v2=video("v2", "Formidable (Kungs Remix)"))
    await take_in(world, copy, "v1", "v2", "deleted")
    assert set(repo.songs) == {"a", "sp", "yt-v2"}
    assert repo.songs["sp"]["added_by"] == repo.songs["yt-v2"]["added_by"] == "youtube"
    assert repo.songs["yt-v2"]["added_at"] == OLD
    state = repo.on("youtube")
    assert state.matches["sp"]["target_id"] == "v1" and state.state["ignored"] == ["deleted"]
    first, second = world.channel.texts
    assert "quelqu'un sur YouTube" in first and "watch?v=v2" in second


async def test_a_video_of_a_song_already_there_is_its_match_or_left_alone(world):
    repo = world.setup(song("a"), spotify=None, connected=False)
    copy = Copy(v1=video("v1", "Formidable"), v2=video("v2", "Formidable (Clip Officiel)"))
    await take_in(world, copy, "v1", "v2")
    assert set(repo.songs) == {"a"} and world.channel.sent == []
    assert repo.on("youtube").matches["a"]["target_id"] == "v1"
    assert repo.on("youtube").state["ignored"] == ["v2"]


async def test_an_outage_leaves_the_additions_for_the_next_run(world):
    spotify = Spotify()
    spotify.down = True
    repo = world.setup(song("a", "Alpha"), spotify=spotify)
    await take_in(world, Copy(v1=video("v1", "Formidable")), "v1")
    assert set(repo.songs) == {"a"} and repo.on("youtube").state == {}


async def test_many_additions_are_announced_together(world):
    repo = world.setup(connected=False)
    names = ["Un", "Deux", "Trois", "Quatre", "Cinq", "Six"]
    copy = Copy(**{f"v{i}": video(f"v{i}", name) for i, name in enumerate(names)})
    await take_in(world, copy, *copy.found)
    assert len(repo.songs) == 6
    [text] = world.channel.texts
    assert "6 chansons" in text and "**Un**" in text
