"""Tests for the change-aware message edit helper.

The contract under test is the ordering: diff first, unarchive only when
something changed, then edit. A periodic refresher must not keep resurrecting
an archived thread just to write the same bytes back.
"""

import pytest
from discord_fakes import FakeChannel, FakeMessage, FakeThread
from interactions import Embed

from src.discord_ext import messages as msgmod
from src.discord_ext.messages import edit_message_if_changed


def a_thread(archived: bool = False) -> FakeThread:
    """A thread (``interactions.ThreadChannel``, patched in per test)."""
    found = FakeThread(4242, "fil", parent=FakeChannel())
    found.archived = archived
    return found


def a_message(*, content="", embeds=None, components=None, channel=None) -> FakeMessage:
    return FakeMessage(
        1234, content=content, embeds=embeds, components=components or [], channel=channel
    )


@pytest.fixture(autouse=True)
def _fake_thread_type(monkeypatch):
    """Make ``unarchive_if_thread`` recognise :class:`FakeThread`."""
    monkeypatch.setattr(msgmod, "ThreadChannel", FakeThread)


def _rendered(embed: Embed) -> Embed:
    """Round-trip an embed the way Discord echoes it back on the message."""
    return Embed.from_dict(embed.to_dict())


# ── Step 1: nothing changed ─────────────────────────────────────────────


async def test_identical_payload_is_a_noop():
    embed = Embed(title="Stats", description="42 joueurs")
    message = a_message(content="", embeds=[_rendered(embed)])

    assert await edit_message_if_changed(message, content="", embeds=[embed]) is False
    assert message.edits == []


async def test_noop_does_not_unarchive_the_thread():
    """The whole point of diffing first: no edit, no thread side effect."""
    thread = a_thread(archived=True)
    embed = Embed(title="Stats", description="42 joueurs")
    message = a_message(embeds=[_rendered(embed)], channel=thread)

    assert await edit_message_if_changed(message, embeds=[embed]) is False
    assert thread.edits == []
    assert thread.archived is True


async def test_changed_content_triggers_an_edit():
    message = a_message(content="ancien")

    assert await edit_message_if_changed(message, content="nouveau") is True
    assert message.edits == [{"content": "nouveau"}]


async def test_changed_embed_triggers_an_edit():
    message = a_message(embeds=[_rendered(Embed(title="a"))])

    assert await edit_message_if_changed(message, embeds=[Embed(title="b")]) is True
    assert len(message.edits) == 1


async def test_changed_components_trigger_an_edit():
    from interactions import ActionRow, Button, ButtonStyle

    row = ActionRow(Button(style=ButtonStyle.PRIMARY, label="Voter", custom_id="v"))
    message = a_message(components=[row])

    assert await edit_message_if_changed(message, components=[row]) is False
    assert await edit_message_if_changed(message, components=[]) is True


async def test_single_embed_kwarg_is_compared_too():
    embed = Embed(title="même")
    message = a_message(embeds=[_rendered(embed)])

    assert await edit_message_if_changed(message, embed=embed) is False
    assert await edit_message_if_changed(message, embed=Embed(title="autre")) is True


# ── Step 1 fallbacks: bias towards editing ──────────────────────────────


async def test_attachments_force_an_edit():
    """A freshly rendered image is opaque to us, so never skip on its account."""
    embed = Embed(title="Stats")
    message = a_message(embeds=[_rendered(embed)])

    assert await edit_message_if_changed(message, embeds=[embed], file=object()) is True


async def test_undiffable_payload_forces_an_edit():
    message = a_message()
    assert await edit_message_if_changed(message, flags=64) is True


async def test_force_skips_the_diff():
    embed = Embed(title="Stats")
    message = a_message(embeds=[_rendered(embed)])

    assert await edit_message_if_changed(message, embeds=[embed], force=True) is True


# ── Normalisation ───────────────────────────────────────────────────────


async def test_cdn_attachment_url_matches_attachment_scheme():
    """Discord rewrites ``attachment://`` to a CDN link on the way back."""
    local = Embed(title="Stats")
    local.set_image("attachment://stats.png")

    echoed = Embed.from_dict(
        {
            "title": "Stats",
            "image": {
                "url": "https://cdn.discordapp.com/attachments/1/2/stats.png?ex=abc&hm=def",
                "proxy_url": "https://media.discordapp.net/attachments/1/2/stats.png",
                "width": 800,
                "height": 600,
            },
        }
    )
    message = a_message(embeds=[echoed])

    assert await edit_message_if_changed(message, embeds=[local]) is False


async def test_foreign_image_url_is_left_alone():
    local = Embed(title="Stats")
    local.set_image("https://example.com/stats.png")
    message = a_message(embeds=[_rendered(local)])

    assert await edit_message_if_changed(message, embeds=[local]) is False

    other = Embed(title="Stats")
    other.set_image("https://example.com/other.png")
    assert await edit_message_if_changed(message, embeds=[other]) is True


async def test_ignore_timestamp_skips_refresh_only_renders():
    old = Embed(title="Stats", timestamp="2024-01-01T00:00:00+00:00")
    new = Embed(title="Stats", timestamp="2024-06-01T12:00:00+00:00")
    message = a_message(embeds=[_rendered(old)])

    assert await edit_message_if_changed(message, embeds=[new]) is True
    message.edits.clear()
    assert await edit_message_if_changed(message, embeds=[new], ignore_timestamp=True) is False


async def test_ignore_timestamp_still_sees_real_changes():
    old = Embed(title="Stats", description="42 joueurs", timestamp="2024-01-01T00:00:00+00:00")
    new = Embed(title="Stats", description="43 joueurs", timestamp="2024-06-01T12:00:00+00:00")
    message = a_message(embeds=[_rendered(old)])

    assert await edit_message_if_changed(message, embeds=[new], ignore_timestamp=True) is True


# ── Steps 2 & 3: unarchive, then edit ───────────────────────────────────


async def test_archived_thread_is_unarchived_before_the_edit():
    order: list[str] = []

    class RecordingThread(FakeThread):
        async def edit(self, **kwargs):
            order.append("unarchive")
            await FakeThread.edit(self, **kwargs)

    class RecordingMessage(FakeMessage):
        async def edit(self, **kwargs):
            order.append("edit")
            await FakeMessage.edit(self, **kwargs)

    thread = RecordingThread(4242, "fil", parent=FakeChannel())
    thread.archived = True
    message = RecordingMessage(1234, content="ancien", channel=thread)

    assert await edit_message_if_changed(message, content="nouveau") is True
    assert order == ["unarchive", "edit"]
    assert thread.edits[0]["archived"] is False
    assert thread.archived is False


async def test_live_thread_is_not_touched():
    thread = a_thread(archived=False)
    message = a_message(content="ancien", channel=thread)

    assert await edit_message_if_changed(message, content="nouveau") is True
    assert thread.edits == []


async def test_plain_channel_is_not_touched():
    class PlainChannel:
        archived = True  # never consulted: not a thread

    message = a_message(content="ancien", channel=PlainChannel())
    assert await edit_message_if_changed(message, content="nouveau") is True


async def test_failing_unarchive_does_not_block_the_edit(caplog):
    class BrokenThread(FakeThread):
        async def edit(self, **kwargs):
            raise RuntimeError("thread locked")

    broken = BrokenThread(4242, "fil", parent=FakeChannel())
    broken.archived = True
    message = a_message(content="ancien", channel=broken)

    assert await edit_message_if_changed(message, content="nouveau") is True
    assert message.edits == [{"content": "nouveau"}]


# ── Editing an embed read back from the message ────────────────────────


async def test_in_place_mutation_hides_the_change():
    """Documents the trap ``copy_embed`` exists for: the diff sees no change."""
    embed = _rendered(Embed(title="Vote").add_field("Votes", "Pas encore de votes"))
    message = a_message(embeds=[embed])

    shown = message.embeds[0]
    shown.fields[0].value = "1 vote (Alice)"

    assert await edit_message_if_changed(message, embeds=[shown]) is False


async def test_copied_embed_edit_is_sent():
    message = a_message(
        embeds=[_rendered(Embed(title="Vote").add_field("Votes", "Pas encore de votes"))]
    )

    shown = message.embeds[0]
    embed = msgmod.copy_embed(shown)
    embed.fields[0].value = "1 vote (Alice)"

    assert await edit_message_if_changed(message, embeds=[embed]) is True
    assert shown.fields[0].value == "Pas encore de votes"  # the copy, not the original
    assert message.edits == [{"embeds": [embed]}]


async def test_unchanged_copy_is_still_a_noop():
    message = a_message(embeds=[_rendered(Embed(title="Vote", description="d"))])

    embed = msgmod.copy_embed(message.embeds[0])

    assert await edit_message_if_changed(message, embeds=[embed]) is False


# ── Components V2 (P22) ─────────────────────────────────────────────────


def _v2_card(text: str):
    from src.discord_ext.look import card_v2

    return card_v2("moduleAgenda", title="Agenda", blocks=[text])


async def test_a_v2_card_unchanged_is_a_noop_even_with_discords_ids():
    from interactions import MessageFlags
    from interactions.models.discord.components import process_components

    sent = process_components([_v2_card("**Demain**\n📅 20:30 · Soirée")])
    # Discord numbers every component on the message it gives back.
    sent[0]["id"] = 1
    for n, part in enumerate(sent[0]["components"], start=2):
        part["id"] = n
    message = a_message(components=sent)
    message.flags = MessageFlags.IS_COMPONENTS_V2
    same = {
        "components": [_v2_card("**Demain**\n📅 20:30 · Soirée")],
        "flags": MessageFlags.IS_COMPONENTS_V2,
    }
    assert await edit_message_if_changed(message, **same) is False
    other = {
        "components": [_v2_card("**Demain**\n📅 21:00 · Soirée")],
        "flags": MessageFlags.IS_COMPONENTS_V2,
    }
    assert await edit_message_if_changed(message, **other) is True


async def test_a_message_that_is_not_v2_yet_differs():
    from interactions import MessageFlags

    message = a_message(components=[])
    message.flags = 0
    payload = {"components": [], "flags": MessageFlags.IS_COMPONENTS_V2}
    assert await edit_message_if_changed(message, **payload) is True


async def test_an_uploaded_image_in_a_v2_card_compares_by_its_name():
    from interactions import MessageFlags
    from interactions.models.discord.components import process_components

    from src.discord_ext.look import embeds_to_v2

    embed = Embed(title="Stats")
    embed.set_image("attachment://stats.png")
    sent = process_components(embeds_to_v2([embed]))
    gallery = sent[0]["components"][-1]
    gallery["items"][0]["media"] = {
        "url": "https://cdn.discordapp.com/attachments/1/2/stats.png?ex=abc",
        "proxy_url": "https://media.discordapp.net/attachments/1/2/stats.png",
        "width": 800,
        "height": 400,
    }
    message = a_message(components=sent)
    message.flags = MessageFlags.IS_COMPONENTS_V2
    payload = {"components": embeds_to_v2([embed]), "flags": MessageFlags.IS_COMPONENTS_V2}
    assert await edit_message_if_changed(message, **payload) is False


def test_no_message_is_edited_around_the_helper():
    """P38: a direct ``message.edit(...)`` skips the diff and the thread unarchive.

    Scans for ``.edit(`` on a name that holds a message (``message``, ``msg``,
    ``recap_message``…) outside the helper itself; channels, threads and events
    are edited directly.
    """
    import ast

    from source_scan import parse, python_files, rel

    offenders = []
    for path in python_files("extensions", "features", "src"):
        if rel(path) == "src/discord_ext/messages.py":
            continue
        for node in ast.walk(parse(path)[0]):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "edit"
            ):
                target = ast.unparse(node.func.value).rsplit(".", 1)[-1].lower()
                if "message" in target or target in ("msg", "origin"):
                    offenders.append(f"{rel(path)}:{node.lineno}")
    assert offenders == [], (
        "edit messages with edit_message_if_changed() (src/discord_ext/messages.py)"
    )
