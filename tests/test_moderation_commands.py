"""Moderation commands: the ban deletion window, the untimeout hierarchy, the DM correction."""

from datetime import datetime

import pytest
from discord_fakes import FakeChannel, FakeCtx, FakeGuild, FakeMember, FakeRole

from extensions.moderation.commands import CommandsMixin
from features.moderation import Infraction


def member(guild, uid, position=0):
    return guild.add_member(FakeMember(uid, f"user{uid}", roles=[FakeRole(position=position)]))


def guild_that(fail=False):
    """The server; with *fail*, Discord refuses its bans and kicks."""
    guild = FakeGuild(1)
    guild.owner_id = 1000
    if fail:

        async def refuse(target, **kwargs):
            raise RuntimeError("Missing Permissions")

        guild.ban = guild.kick = refuse
    return guild


@pytest.fixture
def ext(store_config):
    store_config({"servers": {"1": {"moduleModeration": {"enabled": True, "dmOnAction": True}}}})

    class Ext(CommandsMixin):
        async def dm_target(self, settings, target, text):
            await target.send(text)

        async def log_case(self, *args, **kwargs):
            pass

        async def _record(self, ctx, **kwargs):
            return Infraction(
                id=1,
                guild_id="1",
                user_id="2",
                moderator_id="3",
                type=kwargs["mtype"],
                created_at=datetime.now(),
            )

    return Ext()


async def test_ban_deletes_the_requested_days_of_messages(ext):
    guild = guild_that()
    target = member(guild, 2, position=1)
    ctx = FakeCtx(member(guild, 3, position=10), guild.add_channel(FakeChannel(5)))
    await CommandsMixin.ban.callback(ext, ctx, target, None, 7)
    [(_, ban)] = guild.bans
    assert ban["delete_message_seconds"] == 7 * 86400
    assert "delete_message_days" not in ban


async def test_a_failed_ban_corrects_the_dm(ext):
    guild = guild_that(fail=True)
    target = member(guild, 2, position=1)
    ctx = FakeCtx(member(guild, 3, position=10), guild.add_channel(FakeChannel(5)))
    await CommandsMixin.ban.callback(ext, ctx, target, None, 0)
    assert guild.bans == []
    assert len(target.dms) == 2 and "pas été banni" in target.dms[1]
    # The moderator gets a reference to the logged error, not its text.
    [reply] = ctx.texts
    assert "Missing Permissions" not in reply and "référence" in reply


async def test_untimeout_respects_the_hierarchy(ext):
    guild = guild_that()
    senior = member(guild, 2, position=20)
    ctx = FakeCtx(member(guild, 3, position=10), guild.add_channel(FakeChannel(5)))
    await CommandsMixin.untimeout.callback(ext, ctx, senior, None)
    assert senior.timeouts == []
    assert ctx.replies  # the error reply
