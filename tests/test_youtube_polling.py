"""YouTube polling: one guild or channel failing must not stop the rest, and the key stays out of URLs.

Each server polls with its own key (P37).
"""

import asyncio
import importlib
import sys

import pytest

from src.core.errors import HttpError

API = "https://yt.example/v3/"
KEYS = {"A": "SECRET-KEY-A", "B": "SECRET-KEY-B"}  # pragma: allowlist secret
GUILD_CONFIG = {
    "A": {
        "youtubeApiKey": KEYS["A"],
        "youtubeChannelId": "100",
        "youtubeChannelList": {"@alpha": {"vod": True}},
    },
    "B": {
        "youtubeApiKey": KEYS["B"],
        "youtubeChannelId": "200",
        "youtubeChannelList": {"@broken": {"vod": True}, "@bravo": {"vod": True}},
    },
}


@pytest.fixture
def youtube(store_config):
    store_config(
        {
            "config": {"youtube": {"youtubeApiUrl": API}},
            "servers": {
                guild: {"moduleYoutube": {"enabled": True, **cfg}}
                for guild, cfg in GUILD_CONFIG.items()
            },
        }
    )
    sys.modules.pop("extensions.youtube", None)
    module = importlib.import_module("extensions.youtube")
    yield module
    sys.modules.pop("extensions.youtube", None)


class Channel:
    def __init__(self, guild):
        self._guild_id = guild
        self.sent: list[str] = []
        self.components: list = []

    async def send(self, content, allowed_mentions=None, components=None):
        self.sent.append(content)
        self.components.append(components)


class Bot:
    def __init__(self, channels, failing=()):
        self.channels = channels
        self.failing = set(failing)

    async def fetch_channel(self, channel_id):
        if str(channel_id) in self.failing:
            raise RuntimeError("Unknown Channel")
        return self.channels[str(channel_id)]


class Repo:
    stored: dict = {}
    loads = 0

    def __init__(self, guild_id):
        self.guild_id = guild_id

    async def get_last_video_ids(self):
        type(self).loads += 1
        return self.stored.get(self.guild_id)

    async def save_last_video_ids(self, ids):
        self.stored[self.guild_id] = dict(ids)


def install_fakes(monkeypatch, module, *, latest, calls):
    """Fake the API: *latest* maps handle → newest video id ("boom" raises)."""

    async def fake_fetch(url, return_type="text", headers=None, params=None, **_):
        calls.append({"url": url, "headers": headers or {}, "params": params or {}})
        endpoint = url.rsplit("/", 1)[-1]
        if endpoint == "channels":
            handle = params["forHandle"]
            if latest.get(handle) == "boom":
                raise HttpError("Failed to fetch", url=url, status=404)
            return {"items": [{"contentDetails": {"relatedPlaylists": {"uploads": handle}}}]}
        if endpoint == "playlistItems":
            video = latest[params["playlistId"]]
            return {"items": [{"snippet": {"resourceId": {"videoId": video}}}]}
        return {
            "items": [
                {
                    "snippet": {"liveBroadcastContent": "none"},
                    "contentDetails": {"duration": "PT10M"},
                }
            ]
        }

    async def identity(text, **_):
        return text

    Repo.stored = {}
    Repo.loads = 0
    monkeypatch.setattr("src.integrations.youtube.fetch", fake_fetch)
    monkeypatch.setattr(module, "YoutubeRepository", Repo)
    monkeypatch.setattr(module, "shorten_text", identity)


def make_extension(module, bot):
    ext = object.__new__(module.YoutubeExtension)  # skip interactions' Extension wiring
    ext.bot = bot
    ext.playlist_cache = {}
    return ext


def tick(module, ext):
    asyncio.run(module.YoutubeExtension.check_youtube.callback(ext))


def test_failures_stay_local_and_progress_is_saved(youtube, monkeypatch):
    calls: list = []
    latest = {"alpha": "a1", "broken": "boom", "bravo": "b1"}
    install_fakes(monkeypatch, youtube, latest=latest, calls=calls)
    channels = {"100": Channel("A"), "200": Channel("B")}
    # Both guilds already synced once, on older videos.
    Repo.stored = {"A": {"@alpha": "a0"}, "B": {"@broken": "x0", "@bravo": "b0"}}
    ext = make_extension(youtube, Bot(channels, failing={"100"}))  # guild A's channel is gone

    tick(youtube, ext)

    assert Repo.loads == len(GUILD_CONFIG)  # state read once per tick, not once per guild
    # Guild A failed as a whole; guild B still posted @bravo and saved it.
    assert channels["200"].sent == ["https://www.youtube.com/watch?v=b1"]
    assert Repo.stored["B"] == {"@broken": "x0", "@bravo": "b1"}  # @broken retried next tick
    assert Repo.stored["A"] == {"@alpha": "a0"}

    # Next tick, everything recovered: A posts, B's broken handle comes back.
    ext.bot.failing.clear()
    latest["broken"] = "x1"
    tick(youtube, ext)
    assert channels["100"].sent == ["https://www.youtube.com/watch?v=a1"]
    assert channels["200"].sent[-1] == "https://www.youtube.com/watch?v=x1"
    assert Repo.stored == {"A": {"@alpha": "a1"}, "B": {"@broken": "x1", "@bravo": "b1"}}


def test_a_channel_with_a_mention_role_pings_it_and_offers_the_bell(youtube, monkeypatch):
    """The role leads the post, and its 🔔 button hands it out."""
    calls: list = []
    install_fakes(monkeypatch, youtube, latest={"alpha": "a1"}, calls=calls)
    youtube.YOUTUBE.get("A")["youtubeChannelList"]["@alpha"]["mentionRoleId"] = "555"
    channels = {"100": Channel("A"), "200": Channel("B")}
    Repo.stored = {"A": {"@alpha": "a0"}, "B": {}}
    tick(youtube, make_extension(youtube, Bot(channels)))
    assert channels["100"].sent == ["<@&555> https://www.youtube.com/watch?v=a1"]
    ((button,),) = [row.components for row in channels["100"].components[0]]
    assert button.custom_id == "youtube:alerte:555" and button.label == "M'avertir des vidéos"


def test_initial_sync_records_without_posting(youtube, monkeypatch):
    calls: list = []
    install_fakes(
        monkeypatch, youtube, latest={"alpha": "a1", "broken": "x1", "bravo": "b1"}, calls=calls
    )
    channels = {"100": Channel("A"), "200": Channel("B")}
    ext = make_extension(youtube, Bot(channels))

    tick(youtube, ext)

    assert channels["100"].sent == [] and channels["200"].sent == []
    assert Repo.stored == {"A": {"@alpha": "a1"}, "B": {"@broken": "x1", "@bravo": "b1"}}


def test_api_key_never_appears_in_a_url(youtube, monkeypatch):
    calls: list = []
    install_fakes(
        monkeypatch, youtube, latest={"alpha": "a1", "broken": "x1", "bravo": "b1"}, calls=calls
    )
    Repo.stored = {"A": {"@alpha": "a0"}}
    ext = make_extension(youtube, Bot({"100": Channel("A"), "200": Channel("B")}))

    tick(youtube, ext)

    assert calls
    for call in calls:
        assert "SECRET-KEY" not in call["url"]
        assert "key" not in call["params"]
        assert call["url"].startswith(API)  # the configured base
    # Each server's latest videos are asked with its own key.
    used = {
        call["params"]["playlistId"]: call["headers"]["X-Goog-Api-Key"]
        for call in calls
        if call["url"].endswith("playlistItems")
    }
    assert used == {"alpha": KEYS["A"], "broken": KEYS["B"], "bravo": KEYS["B"]}


def test_a_server_without_its_own_key_is_not_checked(youtube, monkeypatch, store_config):
    calls: list = []
    install_fakes(monkeypatch, youtube, latest={"alpha": "a1"}, calls=calls)
    blank_key = {"enabled": True, **GUILD_CONFIG["A"], "youtubeApiKey": " "}
    no_key = {"enabled": True, **GUILD_CONFIG["B"], "youtubeApiKey": ""}
    store_config(
        {
            "config": {"youtube": {"youtubeApiUrl": API}},
            "servers": {"A": {"moduleYoutube": blank_key}, "B": {"moduleYoutube": no_key}},
        }
    )
    ext = make_extension(youtube, Bot({"100": Channel("A"), "200": Channel("B")}))

    tick(youtube, ext)

    assert calls == []
