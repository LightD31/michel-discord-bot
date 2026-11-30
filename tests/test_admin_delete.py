"""/effacer answers before a long purge, reports what it deleted and checks its message ids."""

from discord_fakes import FakeChannel, FakeCtx, FakeGuild, FakeMember
from interactions import Permissions

from extensions.admin import AdminExtension


def purge_setup(deleted=3):
    """A moderator's /effacer in a channel whose purge reports *deleted* messages.

    Each step is logged in order: the ack, the purge, the reply.
    """
    guild = FakeGuild()
    channel = guild.add_channel(FakeChannel(5))
    channel.purge_result = deleted
    ctx = FakeCtx(guild.add_member(FakeMember(1, "mod", permissions=Permissions.ALL)), channel)
    events = []
    purge, defer, send = channel.purge, ctx.defer, ctx.send

    async def logged_purge(**kwargs):
        events.append(("purge", kwargs))
        return await purge(**kwargs)

    async def logged_defer(**kwargs):
        events.append(("defer", kwargs))
        return await defer(**kwargs)

    async def logged_send(content=None, **kwargs):
        events.append(("send", content))
        return await send(content, **kwargs)

    channel.purge, ctx.defer, ctx.send = logged_purge, logged_defer, logged_send
    return ctx, events


async def test_the_purge_runs_after_the_ack_and_reports_its_count():
    ctx, events = purge_setup(deleted=3)
    await AdminExtension.delete.callback(object(), ctx, 50, None, "123", None)
    assert [name for name, _ in events] == ["defer", "purge", "send"]
    assert events[1][1]["before"] == 123 and "after" not in events[1][1]
    assert events[2][1].startswith("3 message(s)")


async def test_a_malformed_message_id_purges_nothing():
    ctx, events = purge_setup()
    await AdminExtension.delete.callback(object(), ctx, 50, None, "hier", None)
    assert [name for name, _ in events] == ["send"]
    assert "ID de message" in events[0][1]
