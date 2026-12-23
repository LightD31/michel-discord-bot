"""Spotify's vote buttons on their own callbacks (P48): prefixed ids, one path each.

The daily poll's buttons are ``spotify_vote:<choice>``, a proposal's
``spotify_add:<track>:<vote>``; neither module listens to every click any more.
The polls posted before get the new buttons once, at startup.
"""

import importlib
import sys
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from discord_fakes import FakeChannel, FakeCtx, FakeGuild, FakeMember, FakeMessage
from interactions import ActionRow, Button, ButtonStyle

from src.core import clock
from src.discord_ext.look import card

TRACK = "4uLU6hMCjMI75M1A2tKUQC"


@pytest.fixture
def spotify(store_config):
    """The daily and proposals modules, imported against a minimal config."""
    store_config({"config": {}, "servers": {}})
    for name in [m for m in sys.modules if m.startswith("extensions.spotify")]:
        sys.modules.pop(name)
    yield SimpleNamespace(
        daily=importlib.import_module("extensions.spotify.daily"),
        proposals=importlib.import_module("extensions.spotify.proposals"),
        common=importlib.import_module("extensions.spotify._common"),
    )
    for name in [m for m in sys.modules if m.startswith("extensions.spotify")]:
        sys.modules.pop(name)


class Cooldown:
    def __init__(self):
        self.recent: set[str] = set()

    async def is_on_cooldown(self, user_id):
        return user_id in self.recent

    async def record(self, user_id):
        self.recent.add(user_id)


class MemoryVotes:
    """The daily poll's vote record and the proposals, in memory."""

    def __init__(self):
        self.daily: dict[str, dict] = {"t": {"votes": {}}}
        self.proposals: dict[str, dict] = {}
        self.in_a_row = 1

    async def votes_in_a_row(self, user_id):
        return self.in_a_row

    async def record_vote(self, track_id, user_id, vote):
        doc = self.daily.get(track_id)
        if doc is None:
            return None
        doc["votes"][user_id] = vote
        return doc

    async def remove_vote(self, track_id, user_id):
        doc = self.daily.get(track_id)
        if doc is None:
            return None
        doc["votes"].pop(user_id, None)
        return doc

    async def save_addwithvote_vote(self, author_id, vote, song_id):
        poll = self.proposals.get(song_id)
        if poll is None:
            return None
        if vote is None:
            poll["votes"].pop(author_id, None)
        else:
            poll["votes"][author_id] = vote
        return poll

    async def load_addwithvote_data(self):
        return self.proposals


def poll_embed():
    embed = card("moduleSpotify", title="Vote")
    for name in ("Titre", "Artiste", "Album", "Ajoutée par", "Votes"):
        embed.add_field(name=name, value="—")
    return embed


@pytest.fixture
def daily(spotify, monkeypatch):
    cooldown = Cooldown()
    monkeypatch.setattr(spotify.daily, "vote_cooldown", cooldown)
    guild = FakeGuild()
    channel = guild.add_channel(FakeChannel(10))
    poll = FakeMessage(9, content="", embeds=[poll_embed()], channel=channel)
    repo = MemoryVotes()
    server = SimpleNamespace(
        guild_id=str(guild.id),
        channel_id="10",
        repo=repo,
        vote_infos={"message_id": "9", "track_id": "t"},
        discord2name={"7": "Alice", "8": "Bob"},
        shows_member_streaks=True,
    )

    async def ensure_state(s):
        return None

    harness = SimpleNamespace(get_server=lambda gid: server, ensure_state=ensure_state)

    async def click(choice, *, member=7, message=poll):
        ctx = FakeCtx(
            FakeMember(member, guild=guild),
            channel,
            message=message,
            custom_id=f"spotify_vote:{choice}",
        )
        cooldown.recent.clear()
        await spotify.daily.DailyVoteMixin.on_daily_vote.callback(harness, ctx)
        return ctx

    return SimpleNamespace(
        click=click, poll=poll, repo=repo, cooldown=cooldown, harness=harness, server=server
    )


async def test_a_vote_is_recorded_and_counted_on_the_poll(daily):
    ctx = await daily.click("conserver")
    assert daily.repo.daily["t"]["votes"] == {"7": "conserver"}
    assert daily.poll.embeds[0].fields[4].value == "1 vote (Alice)"
    assert "conserver" in ctx.replies[0]["content"] and ctx.replies[0]["ephemeral"]


async def test_a_change_of_vote_replaces_the_first(daily):
    await daily.click("conserver")
    await daily.click("supprimer")
    await daily.click("menfou", member=8)
    assert daily.repo.daily["t"]["votes"] == {"7": "supprimer", "8": "menfou"}
    assert daily.poll.embeds[0].fields[4].value.startswith("2 votes")


async def test_a_voter_alone_sees_their_streak(daily):
    daily.repo.in_a_row = 12
    ctx = await daily.click("conserver")
    assert "Ta série : **12 votes d'affilée**" in ctx.replies[0]["content"]
    assert ctx.replies[0]["ephemeral"]
    ctx = await daily.click("annuler")
    assert "série" not in ctx.replies[0]["content"]
    daily.server.shows_member_streaks = False
    ctx = await daily.click("conserver")
    assert "série" not in ctx.replies[0]["content"]


async def test_annuler_takes_the_vote_back(daily):
    await daily.click("conserver")
    ctx = await daily.click("annuler")
    assert daily.repo.daily["t"]["votes"] == {}
    assert daily.poll.embeds[0].fields[4].value == "0 vote ()"
    assert "annulé" in ctx.replies[0]["content"]


async def test_too_fast_a_second_click_is_refused(daily, spotify):
    guild_channel = daily.poll.channel
    ctx = FakeCtx(
        FakeMember(7, guild=guild_channel.guild),
        guild_channel,
        message=daily.poll,
        custom_id="spotify_vote:conserver",
    )
    daily.cooldown.recent.add("7")
    await spotify.daily.DailyVoteMixin.on_daily_vote.callback(daily.harness, ctx)
    assert daily.repo.daily["t"]["votes"] == {}
    assert spotify.common.TOO_FAST in str(ctx.replies[0])


async def test_a_click_on_an_older_poll_says_it_is_over(daily):
    old = FakeMessage(3, content="", embeds=[poll_embed()], channel=daily.poll.channel)
    ctx = await daily.click("conserver", message=old)
    assert daily.repo.daily["t"]["votes"] == {}
    assert "terminé" in str(ctx.replies[0]) and "épinglé" in str(ctx.replies[0])


def test_only_prefixed_ids_reach_the_daily_vote(spotify):
    """A bare ``annuler`` from another module's button used to reach it."""
    pattern = spotify.daily.DAILY_VOTE_RE
    assert pattern.match("spotify_vote:annuler") and not pattern.match("annuler")
    assert not pattern.match("spotify_vote:autre")
    ids = [b.custom_id for b in spotify.daily.daily_vote_buttons()[0].components]
    assert ids == [f"spotify_vote:{c}" for c in ("conserver", "supprimer", "menfou", "annuler")]
    proposal = spotify.proposals.PROPOSAL_VOTE_RE
    assert proposal.match(f"spotify_add:{TRACK}:yes").groups() == (TRACK, "yes")
    assert not proposal.match(f"addwithvote_{TRACK}_yes")


# ── Proposals ──────────────────────────────────────────────────────────


@pytest.fixture
def proposal(spotify, monkeypatch):
    cooldown = Cooldown()
    monkeypatch.setattr(spotify.proposals, "vote_cooldown", cooldown)
    guild = FakeGuild()
    channel = guild.add_channel(FakeChannel(10))
    message = FakeMessage(20, content="", embeds=[poll_embed()], channel=channel)
    repo = MemoryVotes()
    repo.proposals[TRACK] = {"channel_id": 10, "message_id": 20, "votes": {"7": "yes"}}
    manager = spotify.common.VoteManager(repo, str(guild.id))
    server = SimpleNamespace(guild_id=str(guild.id), vote_manager=manager)
    harness = SimpleNamespace(get_server=lambda gid: server, bot=None)

    async def click(vote, member=8):
        ctx = FakeCtx(
            FakeMember(member, guild=guild),
            channel,
            message=message,
            custom_id=f"spotify_add:{TRACK}:{vote}",
        )
        cooldown.recent.clear()
        await spotify.proposals.ProposalsMixin.on_proposal_vote.callback(harness, ctx)
        return ctx

    return SimpleNamespace(click=click, repo=repo, message=message, guild=guild, channel=channel)


async def test_a_proposal_vote_and_its_withdrawal(proposal):
    await proposal.click("no")
    assert proposal.repo.proposals[TRACK]["votes"] == {"7": "yes", "8": "no"}
    assert proposal.message.embeds[0].fields[4].value.startswith("2 votes")
    ctx = await proposal.click("annuler")
    assert proposal.repo.proposals[TRACK]["votes"] == {"7": "yes"}
    assert "annulé" in ctx.replies[0]["content"]


async def test_a_vote_on_a_closed_proposal_says_what_to_do(proposal):
    del proposal.repo.proposals[TRACK]
    ctx = await proposal.click("yes")
    assert "terminé" in str(ctx.replies[0]) and "/musique proposer" in str(ctx.replies[0])


# ── The polls posted before P48 ────────────────────────────────────────


def posted(channel, message):
    channel.messages[message.id] = message
    return message


def legacy_row(*ids):
    return [ActionRow(*(Button(style=ButtonStyle.SECONDARY, label=i, custom_id=i) for i in ids))]


async def test_the_open_polls_get_the_prefixed_buttons_once(spotify, monkeypatch):
    guild = FakeGuild()
    channel = guild.add_channel(FakeChannel(10))
    daily_poll = posted(
        channel,
        FakeMessage(9, components=legacy_row("conserver", "supprimer", "menfou", "annuler")),
    )
    old_proposal = posted(
        channel, FakeMessage(20, components=legacy_row(f"addwithvote_{TRACK}_yes"))
    )
    new_proposal = posted(
        channel, FakeMessage(21, components=spotify.proposals.proposal_buttons("abc"))
    )
    repo = MemoryVotes()
    repo.proposals = {
        TRACK: {"channel_id": 10, "message_id": 20, "votes": {}},
        "abc": {"channel_id": 10, "message_id": 21, "votes": {}},
    }
    server = SimpleNamespace(
        guild_id=str(guild.id),
        channel_id="10",
        vote_infos={"message_id": "9"},
        vote_manager=spotify.common.VoteManager(repo, str(guild.id)),
    )

    async def fetch_guild_channel(bot, guild_id, channel_id, **kwargs):
        return channel

    monkeypatch.setattr(spotify.daily, "fetch_guild_channel", fetch_guild_channel)
    monkeypatch.setattr(spotify.proposals, "fetch_guild_channel", fetch_guild_channel)
    harness = SimpleNamespace(bot=None)

    assert await spotify.daily.DailyVoteMixin.upgrade_daily_vote_buttons(harness, server)
    assert await spotify.proposals.ProposalsMixin.upgrade_proposal_buttons(harness, server) == 1
    ids = [b.custom_id for b in daily_poll.components[0].components]
    assert ids[0] == "spotify_vote:conserver"
    assert old_proposal.components[0].components[0].custom_id == f"spotify_add:{TRACK}:yes"
    assert new_proposal.edits == []
    # Run again (a reload): nothing left to change.
    assert not await spotify.daily.DailyVoteMixin.upgrade_daily_vote_buttons(harness, server)
    assert await spotify.proposals.ProposalsMixin.upgrade_proposal_buttons(harness, server) == 0


# ── A proposal's close ─────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("votes", "added"),
    [({"7": "yes", "8": "yes", "9": "no"}, True), ({"7": "yes", "8": "no"}, False)],
)
@pytest.mark.parametrize("deleted", [False, True])
async def test_a_proposal_closes_on_a_strict_majority_of_yes(
    spotify, monkeypatch, votes, added, deleted
):
    """Its message deleted, it failed every hour and never closed: the votes still count."""
    guild = FakeGuild()
    channel = guild.add_channel(FakeChannel(10))
    message = channel.messages.setdefault(
        20, FakeMessage(20, components=spotify.proposals.proposal_buttons(TRACK), channel=channel)
    )
    if deleted:
        channel.messages.clear()
    repo = MemoryVotes()
    repo.proposals[TRACK] = {"channel_id": 10, "message_id": 20, "author_id": "7", "votes": votes}
    playlist: list = []

    class Mirror:
        async def song_known_as(self, song_id):
            return None

        async def add_playlist_item(self, song):
            playlist.append(song["_id"])
            return True

    async def track(song_id, market):
        return {
            "id": song_id,
            "name": "Titre",
            "duration_ms": 1000,
            "artists": [{"name": "Artiste"}],
            "album": {"name": "Album"},
        }

    async def embed_song(**kwargs):
        return card("moduleSpotify", title=str(kwargs["embedtype"])), None

    async def vote_embed(yes, no, users, guild_id):
        return card("moduleSpotify", title=f"{yes}-{no}")

    async def fetch_guild_channel(bot, guild_id, channel_id, **kwargs):
        return channel

    monkeypatch.setattr(spotify.proposals, "fetch_guild_channel", fetch_guild_channel)
    monkeypatch.setattr(spotify.proposals, "embed_song", embed_song)
    monkeypatch.setattr(spotify.proposals, "embed_message_vote_add", vote_embed)
    server = SimpleNamespace(
        guild_id=str(guild.id),
        repo=Mirror(),
        spotify2discord={},
        spotify=SimpleNamespace(track=track),
        vote_manager=spotify.common.VoteManager(repo, str(guild.id)),
    )
    harness = SimpleNamespace(bot=None)

    assert await spotify.proposals.ProposalsMixin.endvote(harness, TRACK, server)

    assert playlist == ([TRACK] if added else [])  # the copies follow on their own
    if deleted:
        [message] = channel.sent  # the result, in a message of its own
        assert len(message.embeds) == 2
    assert not message.components and ("pas été ajoutée" not in message.content) == added


@pytest.mark.parametrize(
    ("early", "closes"), [(timedelta(milliseconds=1), True), (timedelta(minutes=1), False)]
)
async def test_a_proposal_closes_at_its_hour_when_the_sweep_wakes_early(
    spotify, monkeypatch, early, closes
):
    deadline = datetime(2026, 12, 22, 18, tzinfo=UTC)
    monkeypatch.setattr(clock, "now", lambda: deadline - early)

    class Repo:
        async def get_addwithvote_doc(self, song_id):
            return {"deadline": deadline.timestamp()}

    manager = spotify.common.VoteManager(Repo(), "1")
    assert await manager.check_deadline(TRACK) is closes
