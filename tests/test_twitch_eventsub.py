"""Regression tests for the Twitch EventSub wiring.

These cover the failure modes that silently killed stream update / stream end
notifications while the polling ``update`` task kept the planning message and
the Discord scheduled event looking healthy.
"""

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from discord_fakes import FakeBot, FakeChannel, FakeGuild
from twitchAPI.type import EventSubSubscriptionConflict

from extensions.twitch import TwitchExtension
from extensions.twitch import eventsub as eventsub_module
from extensions.twitch._common import StreamerInfo
from src.integrations.twitch_auth import TwitchNotConnected

GUILD_ID = 809125340280520724
NOTIF_CHANNEL_ID = "809134370510209054"


def notif_channel() -> FakeChannel:
    """The streamer's notification channel, in their guild."""
    return FakeGuild(GUILD_ID).add_channel(FakeChannel(int(NOTIF_CHANNEL_ID)))


def sent_of(channel: FakeChannel) -> list[dict]:
    """What was posted there: the text, then every argument it was sent with."""
    return [{"content": m.content, **m.sent_with} for m in channel.sent]


async def _agen(items):
    for item in items:
        yield item


class FakeTwitch:
    """Minimal stand-in for the twitchAPI client used by the extension."""

    def __init__(self, live: bool = False) -> None:
        self.live = live
        self.login_error: Exception | None = None

    async def get_refreshed_user_auth_token(self):
        if self.login_error is not None:
            raise self.login_error
        return "tok"

    def get_users(self, user_ids=None, logins=None, **kwargs):
        login = (logins or ["zerator"])[0]
        return _agen(
            [
                SimpleNamespace(
                    id="12345",
                    login=login,
                    display_name=login,
                    profile_image_url="http://img",
                    offline_image_url="http://offline",
                )
            ]
        )

    def get_streams(self, user_id=None, **kwargs):
        stream = SimpleNamespace(
            id="stream-1",
            user_id="12345",
            user_login="zerator",
            title="Titre",
            game_name="Jeu",
            viewer_count=42,
            thumbnail_url="http://thumb/{width}x{height}",
            started_at=datetime.now(UTC),
        )
        return _agen([stream] if self.live else [])

    def get_videos(self, **kwargs):
        return _agen([])


class FakeEventSub:
    """Records subscriptions; optionally fails on chosen topics."""

    def __init__(self, failing: set[str] | None = None) -> None:
        self.calls: list[tuple[str, str]] = []
        self._failing = failing or set()

    def _listener(self, topic: str):
        async def listen(broadcaster_user_id: str, callback):
            if topic in self._failing:
                raise EventSubSubscriptionConflict("subscription already exists")
            self.calls.append((topic, broadcaster_user_id))
            return f"{topic}-id"

        return listen

    def __getattr__(self, name: str):
        if name.startswith("listen_"):
            return self._listener(name)
        raise AttributeError(name)


def _fake_twitch_factory():
    """Stand-in for ``await Twitch(client_id, client_secret)``."""

    async def factory(client_id, client_secret, **kwargs):
        return FakeTwitch()

    return factory


async def _noop(*args, **kwargs) -> None:
    return None


def make_streamer(streamer_id: str = "zerator", guild_id: int = GUILD_ID, **overrides):
    config = {
        "twitchNotificationChannelId": NOTIF_CHANNEL_ID,
        "notifyStreamUpdate": True,
        "notifyStreamEnd": True,
        **overrides,
    }
    streamer = StreamerInfo(guild_id=guild_id, streamer_id=streamer_id, config=config)
    streamer.user_id = "12345"
    streamer.notif_channel = notif_channel()
    return streamer


def make_extension(streamers=None, live: bool = False) -> TwitchExtension:
    """Build an extension instance without touching Discord or the config file."""
    ext = object.__new__(TwitchExtension)
    ext.bot = FakeBot(notif_channel().guild)
    ext.twitch = FakeTwitch(live=live)
    ext.eventsub = None
    ext.stop = False
    ext._run_lock = asyncio.Lock()
    ext.enabled_servers = [str(GUILD_ID)]
    ext.timezone = ZoneInfo("Europe/Paris")
    ext.streamers = {f"{s.guild_id}_{s.streamer_id}": s for s in (streamers or [make_streamer()])}
    return ext


# --------------------------------------------------------------------------
# Websocket liveness
# --------------------------------------------------------------------------


def _fake_socket(receive_done: bool):
    task = SimpleNamespace(done=lambda: receive_done)
    return SimpleNamespace(
        _running=True,
        active_session=SimpleNamespace(id="session-1"),
        _tasks=[task],
    )


def test_eventsub_is_alive_when_receive_loop_runs():
    ext = make_extension()
    ext.eventsub = _fake_socket(receive_done=False)
    assert ext.eventsub_is_alive() is True


def test_eventsub_is_dead_when_receive_loop_finished():
    """twitchAPI leaves _running/active_session set after its receive loop breaks."""
    ext = make_extension()
    ext.eventsub = _fake_socket(receive_done=True)
    assert ext.eventsub_is_alive() is False


def test_eventsub_is_dead_after_a_failed_resubscribe():
    """A reconnect that lost topics must let the watchdog rebuild the socket."""
    ext = make_extension()
    ext.eventsub = _fake_socket(receive_done=False)
    ext.eventsub.resubscribe_failed = True
    assert ext.eventsub_is_alive() is False


def test_eventsub_is_dead_without_socket():
    ext = make_extension()
    assert ext.eventsub_is_alive() is False


def _record_restarts(ext) -> list:
    restarts: list = []

    async def fake_run():
        restarts.append(True)

    ext.run = fake_run
    return restarts


async def test_watchdog_restarts_a_dead_socket():
    ext = make_extension()
    ext.eventsub = _fake_socket(receive_done=True)
    restarts = _record_restarts(ext)

    await TwitchExtension.eventsub_watchdog.callback(ext)
    assert restarts == [True]


async def test_watchdog_leaves_a_healthy_socket_alone():
    ext = make_extension()
    ext.eventsub = _fake_socket(receive_done=False)
    restarts = _record_restarts(ext)

    await TwitchExtension.eventsub_watchdog.callback(ext)
    assert restarts == []


@pytest.mark.parametrize(
    ("error", "restarted"),
    [(TwitchNotConnected(ended=True), [True]), (ConnectionError("down"), [])],
)
async def test_watchdog_notices_an_ended_login_behind_an_open_socket(error, restarted):
    """run() then stops EventSub and tells the owner; an outage leaves the socket alone."""
    ext = make_extension()
    ext.eventsub = _fake_socket(receive_done=False)
    ext.twitch.login_error = error
    restarts = _record_restarts(ext)

    await TwitchExtension.eventsub_watchdog.callback(ext)
    assert restarts == restarted


# --------------------------------------------------------------------------
# Subscription registration
# --------------------------------------------------------------------------


async def test_all_three_topics_are_subscribed():
    ext = make_extension()
    ext.eventsub = FakeEventSub()

    await ext._subscribe_streamer("12345", "zerator")

    assert [topic for topic, _ in ext.eventsub.calls] == [
        "listen_stream_online",
        "listen_stream_offline",
        "listen_channel_update_v2",
    ]


async def test_a_failing_topic_does_not_skip_the_others():
    """stream.online is subscribed first; its failure used to drop offline+update."""
    ext = make_extension()
    ext.eventsub = FakeEventSub(failing={"listen_stream_online"})

    await ext._subscribe_streamer("12345", "zerator")

    assert [topic for topic, _ in ext.eventsub.calls] == [
        "listen_stream_offline",
        "listen_channel_update_v2",
    ]


async def test_start_eventsub_subscribes_a_shared_streamer_once(monkeypatch):
    """Two guilds following the same login must not double-subscribe.

    Twitch answers a duplicate subscription with a 409, and that used to abort
    the remaining topics for the streamer.
    """
    ext = make_extension(streamers=[make_streamer(guild_id=GUILD_ID), make_streamer(guild_id=1234)])
    for streamer in ext.streamers.values():
        streamer.user_id = None

    socket = FakeEventSub()
    socket.start_async = _noop
    purged: list[bool] = []

    async def purge() -> int:
        purged.append(True)
        return 0

    socket.purge_stale_subscriptions = purge
    monkeypatch.setattr(eventsub_module, "BoundedEventSubWebsocket", lambda *a, **kw: socket)
    monkeypatch.setattr(eventsub_module, "BotTwitch", _fake_twitch_factory())
    monkeypatch.setattr(eventsub_module, "bind_account", _noop)
    ext.update = _noop
    ext.client_id = "test-client-id"
    ext.client_secret = "test-client-secret"  # pragma: allowlist secret

    await ext._start_eventsub()

    assert socket.calls == [
        ("listen_stream_online", "12345"),
        ("listen_stream_offline", "12345"),
        ("listen_channel_update_v2", "12345"),
    ]
    # Both guild entries still get their broadcaster id resolved.
    assert {s.user_id for s in ext.streamers.values()} == {"12345"}
    # Old sessions' subscriptions are freed before subscribing again.
    assert purged == [True]


async def test_run_collapses_concurrent_calls():
    ext = make_extension()
    starts = []

    async def slow_start():
        starts.append(True)
        await asyncio.sleep(0.05)

    ext._start_eventsub = slow_start
    await asyncio.gather(ext.run(), ext.run())
    assert starts == [True]


def test_revocation_handler_is_awaitable_by_twitchapi():
    """twitchAPI awaits revocation_handler(payload) directly.

    An ``@listen()`` decorator turned this into an unbound Listener, so the
    restart raised TypeError instead of reconnecting.
    """
    ext = make_extension()
    assert asyncio.iscoroutinefunction(ext.on_revocation)


# --------------------------------------------------------------------------
# Startup hydration
# --------------------------------------------------------------------------


async def test_planning_failure_still_resolves_the_notification_channel():
    """A broken planning message used to abort hydration for that streamer.

    notif_channel then stayed None and every notification was dropped silently.
    """
    ext = make_extension(streamers=[make_streamer(twitchPlanningChannelId="123")])
    streamer = next(iter(ext.streamers.values()))
    streamer.notif_channel = None
    ext._load_streamer_states = _noop
    ext._match_scheduled_event = lambda *a: None

    async def boom(_streamer):
        raise RuntimeError("missing permissions in the planning channel")

    ext._hydrate_planning_message = boom
    ext.bot.fetch_guild = _noop

    await ext._hydrate_streamers()

    assert streamer.notif_channel is not None


# --------------------------------------------------------------------------
# Notification delivery
# --------------------------------------------------------------------------


async def test_stream_end_notification_is_sent():
    ext = make_extension()
    streamer = next(iter(ext.streamers.values()))
    streamer.stream_start_time = datetime.now(UTC) - timedelta(hours=2)
    streamer.stream_title = "Un titre"
    streamer.stream_categories = ["Jeu A", "Jeu B"]

    await ext.send_stream_end_notification(streamer, "ZeratoR")

    assert len(streamer.notif_channel.sent) == 1
    embed = streamer.notif_channel.sent[0].embeds[0]
    assert embed.title == "ZeratoR a terminé son live"
    fields = {f.name: f.value for f in embed.fields}
    assert fields["Durée"] == "2h 0min"
    assert fields["Catégories"] == "• Jeu A\n• Jeu B"


LIVE = SimpleNamespace(
    title="Speedrun <@&1> @everyone",
    game_name="Celeste",
    viewer_count=120,
    thumbnail_url="https://static.example/{width}x{height}.jpg",
)


async def test_a_live_start_pings_the_streamers_role_with_the_admins_text():
    """The role and the message lead the embed; the title can't ping."""
    streamer = make_streamer(
        notifyStreamStart=True,
        twitchMentionRoleId="555",
        twitchNotificationTemplate="{streamer} lance {jeu} : {titre} → {lien}",
    )
    ext = make_extension(streamers=[streamer])

    await ext.send_stream_start_notification(streamer, "ZeratoR", LIVE)

    (sent,) = sent_of(streamer.notif_channel)
    assert sent["content"] == (
        "<@&555> ZeratoR lance Celeste : Speedrun <@&1> @everyone → https://twitch.tv/zerator"
    )
    assert sent["allowed_mentions"].roles == [555]
    assert not sent["allowed_mentions"].parse  # no @everyone from the title
    ((button,),) = [row.components for row in sent["components"]]
    assert button.custom_id == "twitch:alerte:555"


async def test_a_live_start_without_a_role_or_text_is_the_embed_alone():
    streamer = make_streamer(notifyStreamStart=True)
    ext = make_extension(streamers=[streamer])

    await ext.send_stream_start_notification(streamer, "ZeratoR", LIVE)

    (sent,) = sent_of(streamer.notif_channel)
    assert sent["content"] is None and sent["components"] == []
    assert sent["embed"].title == "ZeratoR est en live !"


async def test_stream_end_notification_respects_the_toggle():
    ext = make_extension(streamers=[make_streamer(notifyStreamEnd=False)])
    streamer = next(iter(ext.streamers.values()))

    await ext.send_stream_end_notification(streamer, "ZeratoR")

    assert streamer.notif_channel.sent == []


async def test_stream_end_notification_needs_a_channel():
    ext = make_extension()
    streamer = next(iter(ext.streamers.values()))
    former = streamer.notif_channel
    streamer.notif_channel = None

    await ext.send_stream_end_notification(streamer, "ZeratoR")

    assert former.sent == []
    assert streamer.notif_channel is None


# --------------------------------------------------------------------------
# Stream info without live data (mypy, Q01)
# --------------------------------------------------------------------------


async def test_stream_info_without_live_data_asks_the_channel():
    ext = make_extension()

    async def channel_information(user_id):
        return [
            SimpleNamespace(game_name="Just Chatting", title="Titre", broadcaster_login="zerator")
        ]

    ext.twitch.get_channel_information = channel_information
    # Not offline, but Twitch had no stream to hand over: used to raise AttributeError.
    info = await ext.get_stream_info(None, "41719107", offline=False)
    assert info == ("41719107", "Titre", "Ne joue pas à **Just Chatting**", "zerator")


def test_a_channel_update_before_the_live_data_has_no_viewer_count():
    ext = make_extension()
    event = SimpleNamespace(
        broadcaster_user_id="1",
        broadcaster_user_name="zerator",
        title="Titre",
        category_name="Valorant",
    )
    info = ext.get_stream_info_from_data(SimpleNamespace(event=event), False, None)
    assert info == ("1", "Titre", "Joue à **Valorant**", "zerator")


async def test_without_a_connected_account_run_stops_instead_of_retrying(monkeypatch):
    """P29: no token is not an outage. Retrying every 30 s can't help; connecting reloads."""
    from src.integrations.twitch_auth import TwitchNotConnected

    ext = make_extension()
    starts = []
    shut = []

    async def start():
        starts.append(True)
        raise TwitchNotConnected()

    async def shutdown():
        shut.append(True)

    ext._start_eventsub = start
    ext._shutdown_eventsub = shutdown
    await asyncio.wait_for(ext.run(), timeout=1)
    assert starts == [True] and shut == [True]


@pytest.mark.parametrize(("ended", "told"), [(True, 1), (False, 0)])
async def test_the_owner_is_told_of_an_ended_login_only(monkeypatch, ended, told):
    from src.integrations.twitch_auth import TwitchNotConnected

    ext = make_extension()
    notices = []

    async def start():
        raise TwitchNotConnected(ended=ended)

    async def tell(bot):
        notices.append(bot)

    ext._start_eventsub = start
    monkeypatch.setattr(eventsub_module, "tell_twitch_login_ended", tell)
    await asyncio.wait_for(ext.run(), timeout=1)
    assert len(notices) == told
