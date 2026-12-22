"""A message deleted on Discord reads as ``None``: interactions.py doesn't raise (P54)."""

import inspect
from types import SimpleNamespace

import pytest
from discord_fakes import FakeBot, FakeChannel, FakeGuild
from interactions.models.discord.channel import MessageableMixin

from extensions.confrerie.review import ReviewMixin
from features.confrerie.drafts import SOURCE_DEMANDE, Draft
from features.secretsanta import SecretSantaSession
from features.suggestions.models import Suggestion
from src.core import clock
from src.discord_ext import secretsanta, suggestions


@pytest.fixture
def guild(store_config):
    store_config({"servers": {}})
    guild = FakeGuild(1)
    guild.add_channel(FakeChannel(10))
    return guild


async def test_the_fake_answers_as_the_library_does(guild):
    """The fake raised ``NotFound``, so no test saw what a deleted poll did."""
    assert "except NotFound:\n            return None" in inspect.getsource(
        MessageableMixin.fetch_message
    )
    assert await guild.channels[10].fetch_message(999) is None


async def test_a_secret_santa_is_cancelled_without_its_announcement(guild, caplog):
    session = SecretSantaSession("guild_1", channel_id=10, message_id=999)
    await secretsanta.close_announcement(FakeBot(guild), session)
    assert caplog.records == []


async def test_a_suggestion_is_decided_without_its_card(guild, caplog):
    suggestion = Suggestion(
        id=1,
        guild_id="1",
        channel_id="10",
        message_id="999",
        author_id="7",
        text="Un bot",
        status="approved",
        created_at=clock.now(),
    )
    decider = SimpleNamespace(id="7", name="Zoé")
    await suggestions.show_decision(FakeBot(guild), "1", "Serveur", suggestion, {}, decider)
    assert caplog.records == []


async def test_a_draft_is_reviewed_without_its_message(guild, caplog):
    harness = object.__new__(ReviewMixin)
    harness.bot = FakeBot(guild)
    draft = Draft(
        id="d",
        guild_id="1",
        submitter_id=7,
        title="Texte",
        source=SOURCE_DEMANDE,
        review_channel_id=10,
        review_message_id=999,
    )
    await harness._refresh_review_message(draft, "Accepté")
    assert caplog.records == []
