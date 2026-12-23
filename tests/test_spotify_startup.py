"""Spotify's tasks start even when a guild's state can't be read at startup (B05)."""

import importlib
import sys

import pytest

from src.core.errors import DatabaseError

TASKS = (
    "check_playlist_changes",
    "randomvote",
    "reminder_check",
    "check_for_end",
    "new_titles_playlist",
    "mirror_playlists",
    "check_login",
)


class FakeTask:
    def __init__(self):
        self.running = False
        self.starts = 0

    def start(self):
        self.running = True
        self.starts += 1


class Repo:
    def __init__(self):
        self.down = True
        self.kept: dict = {}  # what a former run saved with the vote
        self.votes_read = 0

    async def get_vote_infos(self):
        if self.down:
            raise DatabaseError("mongo down")
        return {"_id": "x", "message_id": "5", "track_id": "t"} | self.kept

    async def find_vote_docs(self, query):
        self.votes_read += 1
        days = {"a": "2026-12-01", "b": "2026-12-02", "t": "2026-12-03"}
        closed = {"state": "conservée"}
        return {k: {"_id": k, "date": d} | (closed if k != "t" else {}) for k, d in days.items()}

    async def get_snapshot(self):
        return None

    async def list_reminders(self):
        return [{"_id": "2026-01-01 20:00:00", "user_ids": [1]}]

    async def reattribute_added_by(self, mapping):
        return 0

    async def added_by_counts(self):
        return {}


@pytest.fixture
def spotify(store_config):
    store_config(
        {
            "config": {},
            "servers": {"1": {"moduleSpotify": {"enabled": True}}},
        }
    )
    for name in [m for m in sys.modules if m.startswith("extensions.spotify")]:
        del sys.modules[name]
    module = importlib.import_module("extensions.spotify")
    yield module
    for name in [m for m in sys.modules if m.startswith("extensions.spotify")]:
        del sys.modules[name]


def test_the_extension_imports_with_no_global_config(store_config):
    """It read ``config["misc"]["dataFolder"]`` at import, and nothing used it (Q8)."""
    store_config({"config": {}, "servers": {}})
    for name in [m for m in sys.modules if m.startswith("extensions.spotify")]:
        del sys.modules[name]
    try:
        assert importlib.import_module("extensions.spotify").SpotifyExtension
    finally:
        for name in [m for m in sys.modules if m.startswith("extensions.spotify")]:
            del sys.modules[name]


def make_extension(module):
    ext = object.__new__(module.SpotifyExtension)
    for name in TASKS:
        setattr(ext, name, FakeTask())
    server = module.SERVERS["1"]
    server.repo = Repo()
    return ext, server


async def test_tasks_start_when_the_state_cant_be_read(spotify):
    ext, server = make_extension(spotify)

    await spotify.SpotifyExtension.on_startup.callback(ext)

    assert all(getattr(ext, name).running for name in TASKS)
    assert server.loaded is False


async def test_the_state_is_loaded_on_first_use_once_mongodb_is_back(spotify):
    ext, server = make_extension(spotify)
    await spotify.SpotifyExtension.on_startup.callback(ext)

    with pytest.raises(DatabaseError):
        await ext.ensure_state(server)
    server.repo.down = False
    await ext.ensure_state(server)

    assert server.loaded is True
    assert server.vote_infos.items() >= {"message_id": "5", "track_id": "t"}.items()
    assert len(server.reminders) == 1


async def test_past_votes_give_the_streak_its_start_once(spotify):
    ext, server = make_extension(spotify)
    server.repo.down = False
    await ext.load_voteinfos(server)
    assert server.vote_infos["streak"] == 2

    server.repo.kept = {"past_votes_counted": True, "streak": 0, "best_streak": 9}
    await ext.load_voteinfos(server)
    assert (server.vote_infos["streak"], server.vote_infos["best_streak"]) == (0, 9)
    assert server.repo.votes_read == 1


async def test_a_second_startup_doesnt_restart_running_tasks(spotify):
    ext, server = make_extension(spotify)
    server.repo.down = False
    await spotify.SpotifyExtension.on_startup.callback(ext)
    await spotify.SpotifyExtension.on_startup.callback(ext)
    assert all(getattr(ext, name).starts == 1 for name in TASKS)


class Untouchable:
    def __getattr__(self, name):
        raise AssertionError(f"Spotify called ({name}) with no découvertes playlist set")


async def test_no_decouvertes_playlist_means_nothing_to_rebuild(spotify, monkeypatch):
    """``spotifyNewPlaylistId`` is optional: spotipy raised on ``None`` (MICHEL-DISCORD-BOT-1/5)."""
    ext, server = make_extension(spotify)
    monkeypatch.setattr(type(server), "spotify", property(lambda self: Untouchable()))
    monkeypatch.setattr(type(server), "playlist_id", property(lambda self: "main"))

    await spotify.SpotifyExtension._new_titles_playlist_for_server(ext, server)
