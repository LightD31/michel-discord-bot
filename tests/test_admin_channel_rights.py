"""Admin commands acting on another channel check the author's rights there.

Discord checks a command's default permissions in the channel it is run from;
the bot then acts on the target channel with its own rights.
"""

from types import SimpleNamespace

import pytest
from discord_fakes import FakeChannel, FakeCtx, FakeGuild, FakeMember, FakeRole
from interactions import Permissions, errors

from extensions.admin import AdminExtension
from src.discord_ext.channels import member_can
from src.discord_ext.errors import failure_reply
from src.discord_ext.mentions import mentions_member_could_send

MOD_RIGHTS = Permissions.VIEW_CHANNEL | Permissions.SEND_MESSAGES | Permissions.MANAGE_MESSAGES

GUILD = FakeGuild()
AUTHOR = GUILD.add_member(FakeMember(1, "mod"))


def channel_with(rights, *, roles=None):
    """A channel of the guild where AUTHOR holds *rights*; *roles* are the guild's."""
    for role in (roles or {}).values():
        GUILD.add_role(role)
    channel = GUILD.add_channel(FakeChannel(5, "general"))
    channel.overrides[AUTHOR.id] = rights
    channel.purge_result = 1
    return channel


def ctx_in(channel=None):
    return FakeCtx(AUTHOR, channel)


def replies(ctx):
    return ctx.texts


def forbidden():
    response = SimpleNamespace(status=403, reason="Forbidden", method="PATCH", url="/x")
    return errors.Forbidden(response, {"message": "Missing Permissions", "code": 50013})


# member_can ------------------------------------------------------------------


def test_member_can_needs_every_bit():
    channel = channel_with(Permissions.VIEW_CHANNEL)
    assert member_can(AUTHOR, channel, Permissions.VIEW_CHANNEL)
    assert not member_can(AUTHOR, channel, Permissions.VIEW_CHANNEL | Permissions.SEND_MESSAGES)


@pytest.mark.parametrize("error", [RuntimeError("other guild"), AttributeError("no guild")])
def test_member_can_says_no_when_it_cant_tell(error):
    def raising(member):
        raise error

    assert not member_can(AUTHOR, SimpleNamespace(permissions_for=raising), Permissions.NONE)
    assert not member_can(AUTHOR, SimpleNamespace(), Permissions.NONE)  # a DM channel
    assert not member_can(None, channel_with(Permissions.ALL), Permissions.NONE)


# The commands -----------------------------------------------------------------


async def test_delete_refuses_a_channel_where_the_author_cant_manage_messages():
    target = channel_with(Permissions.VIEW_CHANNEL | Permissions.SEND_MESSAGES)
    ctx = ctx_in(channel_with(MOD_RIGHTS))
    await AdminExtension.delete.callback(object(), ctx, 10, target, None, None)
    assert target.untouched
    assert "<#5>" in replies(ctx)[0]


async def test_send_refuses_a_channel_the_author_cant_write_in():
    target = channel_with(Permissions.VIEW_CHANNEL)
    ctx = ctx_in()
    await AdminExtension.send.callback(object(), ctx, "salut", target)
    assert target.untouched


async def test_send_pings_only_what_the_author_could_ping():
    roles = {7: FakeRole(7, mentionable=True), 8: FakeRole(8, mentionable=False)}
    target = channel_with(MOD_RIGHTS, roles=roles)
    ctx = ctx_in()
    await AdminExtension.send.callback(object(), ctx, "@everyone <@&7> <@&8> <@42>", target)
    [sent] = target.sent
    allowed = sent.sent_with["allowed_mentions"]
    assert allowed.parse == []
    assert allowed.roles == [7] and allowed.users == [42]


def test_mention_everyone_lets_every_written_mention_through():
    target = channel_with(MOD_RIGHTS | Permissions.MENTION_EVERYONE)
    allowed = mentions_member_could_send(AUTHOR, target, "@here <@&8>")
    assert allowed.parse == ["everyone"] and allowed.roles == [8]


@pytest.mark.parametrize("command", ["lock", "unlock"])
async def test_lock_and_unlock_refuse_a_channel_the_author_cant_manage(command):
    target = channel_with(MOD_RIGHTS)
    ctx = ctx_in()
    await getattr(AdminExtension, command).callback(object(), ctx, target)
    assert target.untouched


async def test_slowmode_reports_a_refusal_without_the_library_text():
    target = channel_with(Permissions.VIEW_CHANNEL | Permissions.MANAGE_CHANNELS)
    target.edit_error = forbidden()
    ctx = ctx_in()
    await AdminExtension.slowmode.callback(object(), ctx, 10, target)
    [reply] = replies(ctx)
    assert "droits nécessaires" in reply
    assert "50013" not in reply and "Missing" not in reply


def test_an_unexpected_failure_gets_a_reference(caplog):
    import logging

    logger = logging.getLogger("test.failure")
    with caplog.at_level(logging.ERROR, logger="test.failure"):
        reply = failure_reply("Impossible de bannir ce membre", KeyError("secret"), logger)
    assert "secret" not in reply and "référence" in reply
    assert caplog.records[0].exc_info is not None
