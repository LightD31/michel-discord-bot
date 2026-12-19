"""The Spotify extension's copies task (extensions/spotify/mirror.py)."""

import importlib
import sys
from datetime import UTC, datetime

import pytest
from discord_fakes import FakeBot, FakeChannel, FakeGuild

from features.spotify.mirror import MirrorReport, QuotaExceeded
from src.integrations.deezer import DeezerNotConnected
from src.integrations.spotify import SpotifyNotConnected
from src.integrations.youtube_playlists import YoutubeNotConnected

UNTIL = datetime(2026, 12, 18, 8, 0, tzinfo=UTC)
YOUTUBE_APP = {
    "youtubeClientId": "cid",
    "youtubeClientSecret": "s",  # pragma: allowlist secret
    "googleAuthUrl": "https://g/auth",
    "googleTokenUrl": "https://g/token",
    "youtubeApiUrl": "https://g/yt",
}


@pytest.fixture
def load(store_config):
    def loader(settings, *, config=None, server=None):
        store_config(
            {
                "config": config or {},
                "servers": {
                    "1": {
                        **(server or {}),
                        "moduleSpotify": {
                            "enabled": True,
                            "spotifyPlaylistId": "spl",
                            **settings,
                        },
                    }
                },
            }
        )
        for name in [m for m in sys.modules if m.startswith("extensions.spotify")]:
            del sys.modules[name]
        return importlib.import_module("extensions.spotify.mirror")

    yield loader
    for name in [m for m in sys.modules if m.startswith("extensions.spotify")]:
        del sys.modules[name]


class Repo:
    def __init__(self, items=None, states=None):
        self.items = items if items is not None else {"a": {"_id": "a", "name": "A"}}
        self.states = states or {}
        self.errors: list[tuple[str, str]] = []
        self.isrcs: dict[str, str] = {}

    async def find_playlist_items(self, query):
        return self.items

    async def record_mirror_error(self, service, message, at):
        self.errors.append((service, message))

    async def mirror_state(self, service):
        return self.states.get(service)

    async def set_mirror_login_ended(self, service, at, *, told):
        self.states[service]["login_ended"] = {"at": at, "told": told}

    async def clear_mirror_login_ended(self, service):
        self.states.get(service, {}).pop("login_ended", None)

    async def set_playlist_isrc(self, track_id, isrc):
        self.isrcs[track_id] = isrc


class Spotify:
    def __init__(self, fail=False):
        self.fail = fail

    async def playlist(self, playlist_id, fields):
        if self.fail:
            raise self.error()
        return {"name": "Les sons du serveur"}

    async def track(self, track_id):
        if self.fail:
            raise self.error()
        return {"external_ids": {"isrc": "frum70902424"}}

    @staticmethod
    def error():
        import requests

        return requests.exceptions.ConnectionError("down")


def server_of(monkeypatch, module, repo, *, connected=True, spotify=None):
    server = module.SERVERS["1"]
    monkeypatch.setattr(server, "repo", repo)
    monkeypatch.setattr(type(server), "connected", property(lambda self: connected))
    monkeypatch.setattr(type(server), "spotify", property(lambda self: spotify or Spotify()))
    return server


def extension(module):
    return object.__new__(module.MirrorMixin)


def test_which_copies_and_which_links(load):
    module = load({})
    assert module.mirrored_services({"mirrorYoutube": True, "mirrorDeezer": "yes"}) == ["youtube"]
    assert module.listed_publicly("youtube", {}) and module.listed_publicly("deezer", {})
    assert not module.listed_publicly("youtube", {"youtubePrivacy": "private"})
    assert not module.listed_publicly("deezer", {"deezerPublic": False})


async def test_the_task_skips_a_server_with_nothing_to_copy(load, monkeypatch):
    module = load({})
    ran = []

    async def mirror_service(self, server, settings, service):
        ran.append(service)

    monkeypatch.setattr(module.MirrorMixin, "_mirror_service", mirror_service)
    await module.MirrorMixin.mirror_playlists.callback(extension(module))
    assert ran == []
    # Spotify disconnected: the other copies go on.
    module = load({"mirrorDeezer": True})
    monkeypatch.setattr(module.MirrorMixin, "_mirror_service", mirror_service)
    server_of(monkeypatch, module, Repo(), connected=False)
    await module.MirrorMixin.mirror_playlists.callback(extension(module))
    assert ran == ["deezer"]


@pytest.mark.parametrize(
    ("error", "message"),
    [
        (QuotaExceeded(UNTIL), "Quota épuisé"),
        (YoutubeNotConnected(), "YouTube n'est pas connecté"),
        (RuntimeError("boom"), "boom"),
    ],
)
async def test_a_failed_run_is_recorded_for_the_dashboard(load, monkeypatch, error, message):
    module = load({"mirrorYoutube": True})
    repo = Repo()
    server = server_of(monkeypatch, module, repo)

    async def mirror_once(self, server, settings, service):
        raise error

    monkeypatch.setattr(module.MirrorMixin, "mirror_once", mirror_once)
    await extension(module)._mirror_service(server, {}, "youtube")
    assert repo.errors[0][0] == "youtube" and message in repo.errors[0][1]


async def test_a_run_that_changed_something_is_logged(load, monkeypatch, caplog):
    module = load({"mirrorYoutube": True})
    server = server_of(monkeypatch, module, Repo())

    async def mirror_once(self, server, settings, service):
        return MirrorReport("youtube", created=True, added=2)

    monkeypatch.setattr(module.MirrorMixin, "mirror_once", mirror_once)
    await extension(module)._mirror_service(server, {}, "youtube")
    assert "2 ajouté(s)" in caplog.text and "playlist créée" in caplog.text


async def test_an_unread_playlist_is_not_copied(load, monkeypatch):
    module = load({"mirrorYoutube": True})
    server = server_of(monkeypatch, module, Repo(items={}))
    assert await extension(module).mirror_once(server, YOUTUBE_APP, "youtube") is None


async def test_youtube_runs_on_the_servers_account(load, monkeypatch):
    module = load({"mirrorYoutube": True})
    server = server_of(monkeypatch, module, Repo(items={"b": {"_id": "b"}, "a": {"_id": "a"}}))
    seen = {}

    async def sync_mirror(store, target, tracks, *, now, title, description, fill_isrc=None):
        seen.update(target=target, tracks=[t.spotify_id for t in tracks], title=await title())
        seen["description"] = description
        return MirrorReport("youtube")

    monkeypatch.setattr(module, "sync_mirror", sync_mirror)
    settings = {**YOUTUBE_APP, "youtubePrivacy": "public"}
    await extension(module).mirror_once(server, settings, "youtube")
    assert seen["target"].service == "youtube" and seen["target"]._privacy == "public"
    assert seen["title"] == "Les sons du serveur"
    assert "https://open.spotify.com/playlist/spl" in seen["description"]


async def test_deezer_runs_in_its_own_session_and_fills_isrcs(load, monkeypatch):
    module = load({"mirrorDeezer": True})
    repo = Repo()
    server = server_of(monkeypatch, module, repo, spotify=Spotify())
    opened = []

    class Session:
        def __init__(self, gateway, arl):
            opened.append((gateway, arl))

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            opened.append("closed")

    async def sync_mirror(store, target, tracks, *, now, title, description, fill_isrc=None):
        filled = await fill_isrc(tracks[0])
        assert filled.isrc == "FRUM70902424" and target._public is False
        return MirrorReport("deezer")

    monkeypatch.setattr(module.deezer, "DeezerSession", Session)
    monkeypatch.setattr(module, "sync_mirror", sync_mirror)
    settings = {
        "deezerArl": "arl",
        "deezerGatewayUrl": "https://gw",
        "deezerApiUrl": "https://api",
        "deezerPublic": False,
    }
    await extension(module).mirror_once(server, settings, "deezer")
    assert opened == [("https://gw", "arl"), "closed"]
    assert repo.isrcs == {"a": "FRUM70902424"}


async def test_deezer_without_its_settings_is_not_connected(load, monkeypatch):
    module = load({"mirrorDeezer": True})
    server = server_of(monkeypatch, module, Repo())
    with pytest.raises(module.deezer.DeezerNotConnected):
        await extension(module).mirror_once(server, {}, "deezer")


async def test_spotify_down_leaves_a_default_title_and_no_isrc(load, monkeypatch):
    module = load({"mirrorDeezer": True})
    repo = Repo()
    server = server_of(monkeypatch, module, repo, spotify=Spotify(fail=True))

    class Session:
        def __init__(self, *args):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            pass

    async def sync_mirror(store, target, tracks, *, now, title, description, fill_isrc=None):
        assert await title() == module.FALLBACK_TITLE
        assert (await fill_isrc(tracks[0])).isrc is None
        return MirrorReport("deezer")

    monkeypatch.setattr(module.deezer, "DeezerSession", Session)
    monkeypatch.setattr(module, "sync_mirror", sync_mirror)
    settings = {"deezerArl": "a", "deezerGatewayUrl": "https://gw", "deezerApiUrl": "https://api"}
    await extension(module).mirror_once(server, settings, "deezer")
    assert repo.isrcs == {}


async def test_the_recap_links_the_listed_copies(load, monkeypatch):
    module = load({"mirrorYoutube": True, "mirrorDeezer": True, "deezerPublic": False})
    states = {"youtube": {"playlist_id": "PL1"}, "deezer": {"playlist_id": "42"}}
    server = server_of(monkeypatch, module, Repo(states=states))
    shortened = []

    async def shorten_keyed(key, url, **kwargs):
        shortened.append((key, url))
        return "https://s.example/yt"

    monkeypatch.setattr(module, "shorten_keyed", shorten_keyed)
    assert await extension(module).mirror_links(server) == [
        ("YouTube Music", "https://s.example/yt")
    ]
    assert shortened == [("spotify-youtube-1", "https://music.youtube.com/playlist?list=PL1")]

    server.repo.states = {}
    assert await extension(module).mirror_links(server) == []


def test_the_recap_is_a_card_with_every_link(load):
    """The recap is a V2 card: size, one line of platforms, the public page, how to add."""
    module = load({})
    common = sys.modules["extensions.spotify._common"]
    card = common.recap_card(
        12,
        "47 min",
        [("Spotify", "https://open.spotify.com/playlist/spl"), ("Deezer", "https://s.example/dz")],
        "https://s.example/page",
    )
    texts = "\n".join(c.content for c in card.components if hasattr(c, "content"))
    assert common.RECAP_TITLE in texts
    assert "**12** chansons pour **47 min**" in texts
    assert (
        "🎧 Écouter sur [Spotify](https://open.spotify.com/playlist/spl) · "
        "[Deezer](https://s.example/dz)"
    ) in texts
    assert "📊 [Liens d'écoute et votes](https://s.example/page)" in texts
    assert "`/musique ajouter" in texts

    bare = common.recap_card(1, "3 min", [])
    texts = "\n".join(c.content for c in bare.components if hasattr(c, "content"))
    assert "**1** chanson pour **3 min**" in texts
    assert "Écouter sur" not in texts and "📊" not in texts
    assert module  # loaded with the server's config


def test_the_recap_button_opens_the_public_page_else_spotify(load):
    load({})
    common = sys.modules["extensions.spotify._common"]
    spotify = [("Spotify", "https://open.spotify.com/playlist/spl")]

    def url_of(rows):
        (row,) = rows
        (button,) = row.components
        assert button.label == "Écouter"
        return button.url

    assert (
        url_of(common.recap_buttons(spotify, "https://s.example/page")) == "https://s.example/page"
    )
    assert url_of(common.recap_buttons(spotify)) == "https://open.spotify.com/playlist/spl"
    assert common.recap_buttons([]) == []


# --- A login the service ended ----------------------------------------------------------


@pytest.fixture
def copy(load, monkeypatch):
    """Server 1's copies, each run ending as ``copy.run(service, outcome)`` says."""
    module = load(
        {"mirrorYoutube": True, "mirrorDeezer": True, "spotifyChannelId": "10"},
        config={"webui": {"enabled": True, "baseUrl": "https://michel.example"}},
    )

    class Copy:
        repo = Repo(states={"youtube": {"account_id": "a"}, "deezer": {"account_id": "b"}})
        channel = FakeChannel(10, "musique")

        async def run(self, service, outcome):
            async def mirror_once(ext, server, settings, service):
                if isinstance(outcome, Exception):
                    raise outcome
                return outcome

            monkeypatch.setattr(module.MirrorMixin, "mirror_once", mirror_once)
            await self.ext._mirror_service(self.server, {}, service)

        @property
        def titles(self):
            return [m.sent_with["embeds"][0].title for m in self.channel.sent]

    it = Copy()
    guild = FakeGuild(1)
    guild.add_channel(it.channel)
    it.channel.guild = guild
    it.server = server_of(monkeypatch, module, it.repo)
    it.ext = extension(module)
    it.ext.bot = FakeBot(guild)
    return it


@pytest.mark.parametrize(
    ("service", "error", "name"),
    [
        ("youtube", YoutubeNotConnected(ended=True), "YouTube"),
        ("deezer", DeezerNotConnected(ended=True), "Deezer"),
    ],
)
async def test_the_server_is_told_once_from_the_second_refused_run(copy, service, error, name):
    await copy.run(service, error)
    assert copy.titles == []
    for _ in range(3):
        await copy.run(service, error)
    assert copy.titles == [f"🔌 {name} est déconnecté"]
    sent = copy.channel.sent[0].sent_with
    assert sent["components"][0].url == "https://michel.example/#/module/1/moduleSpotify"
    assert sent["components"][0].label == f"Reconnecter {name}"

    # Connected again, then ended again: another notice.
    await copy.run(service, MirrorReport(service))
    for _ in range(2):
        await copy.run(service, error)
    assert len(copy.titles) == 2


async def test_one_odd_answer_says_nothing(copy):
    for _ in range(3):
        await copy.run("deezer", DeezerNotConnected(ended=True))
        await copy.run("deezer", MirrorReport("deezer", skipped="à jour"))
    assert copy.titles == []


async def test_a_skipped_youtube_run_proves_nothing(copy):
    for _ in range(2):
        await copy.run("youtube", YoutubeNotConnected(ended=True))
    await copy.run("youtube", MirrorReport("youtube", skipped="à jour"))
    for _ in range(2):
        await copy.run("youtube", YoutubeNotConnected(ended=True))
    assert len(copy.titles) == 1


@pytest.mark.parametrize(
    "error", [YoutubeNotConnected(), SpotifyNotConnected(), RuntimeError("boom")]
)
async def test_other_failures_are_not_an_ended_login(copy, error):
    for _ in range(3):
        await copy.run("youtube", error)
    assert copy.titles == []


async def test_a_copy_that_never_worked_says_nothing(copy):
    copy.repo.states = {}
    for _ in range(3):
        await copy.run("deezer", DeezerNotConnected(ended=True))
    assert copy.titles == []


async def test_a_notice_discord_refused_is_sent_at_the_next_run(copy, monkeypatch):
    error = YoutubeNotConnected(ended=True)
    send = copy.channel.send

    async def failing(*args, **kwargs):
        raise TimeoutError

    await copy.run("youtube", error)
    monkeypatch.setattr(copy.channel, "send", failing)
    await copy.run("youtube", error)
    monkeypatch.setattr(copy.channel, "send", send)
    await copy.run("youtube", error)
    assert len(copy.titles) == 1
