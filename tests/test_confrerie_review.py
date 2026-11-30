"""Owner review of drafts: permissions, single approval, Notion failures, notices."""

import pytest
from confrerie_fixtures import OEUVRES_SCHEMA
from discord_fakes import FakeBot, FakeChannel, FakeCtx, FakeGuild, FakeUser

from extensions.confrerie.review import ReviewMixin, review_buttons
from features.confrerie.drafts import (
    SOURCE_DEFI,
    SOURCE_DEMANDE,
    STATUS_APPROVED,
    STATUS_PENDING,
    STATUS_PROCESSING,
    STATUS_REJECTED,
    Draft,
    demande_draft_id,
)

OWNER_ID = 1000
MEMBER_ID = 2000


class FakeRepo:
    def __init__(self, *drafts: Draft) -> None:
        self.docs = {d.id: d.to_doc() for d in drafts}

    def _draft(self, draft_id):
        doc = self.docs.get(draft_id)
        return Draft.from_doc(doc) if doc else None

    async def insert_if_new(self, draft):
        if draft.id in self.docs:
            return False
        self.docs[draft.id] = draft.to_doc()
        return True

    async def get(self, draft_id):
        return self._draft(draft_id)

    async def save(self, draft):
        self.docs[draft.id] = draft.to_doc()

    async def claim(self, draft_id):
        doc = self.docs.get(draft_id)
        if not doc or doc["status"] != STATUS_PENDING:
            return None
        doc["status"] = STATUS_PROCESSING
        return self._draft(draft_id)

    async def set_status(self, draft_id, status, **fields):
        self.docs[draft_id].update(status=status, **fields)

    async def delete(self, draft_id):
        self.docs.pop(draft_id, None)

    def status(self, draft_id):
        return self.docs[draft_id]["status"]


class FakeNotion:
    def __init__(self, fail: bool = False) -> None:
        self.fail = fail
        self.created: list[dict] = []

    async def get_properties_schema(self, database_id):
        return OEUVRES_SCHEMA

    async def create_page(self, database_id, properties):
        if self.fail:
            raise RuntimeError("Notion down")
        self.created.append(properties)
        return {"id": "page", "public_url": "https://confrerie.notion.site/page"}


def review_bot() -> FakeBot:
    """The drafts' guild (9), its thread (1), and the owner and the member by DM."""
    guild = FakeGuild(9)
    guild.add_channel(FakeChannel(1, "propositions"))
    bot = FakeBot(guild)
    bot.users = {MEMBER_ID: FakeUser(MEMBER_ID), OWNER_ID: FakeUser(OWNER_ID)}
    return bot


def owner_ctx(custom_id: str, author_id: int = OWNER_ID) -> FakeCtx:
    """A button or modal in a DM to the owner: the draft's guild comes from the draft itself."""
    return FakeCtx(FakeUser(author_id), custom_id=custom_id)


class Harness(ReviewMixin):
    def __init__(self, repo: FakeRepo, notion: FakeNotion) -> None:
        self.repo = repo
        self.notion_client = notion
        self.bot = review_bot()
        self.thread = self.bot.get_channel(1)

    def notion(self, settings):
        return self.notion_client

    def _drafts(self, guild_id):
        assert str(guild_id) == "9"
        return self.repo


@pytest.fixture(autouse=True)
def _config(store_config):
    settings = {
        "enabled": True,
        "confrerieOwnerId": str(OWNER_ID),
        "confrerieNotionDbOeuvresId": "db",
    }
    store_config({"config": {"discord": {}}, "servers": {"9": {"moduleConfrerie": settings}}})


def _draft(source=SOURCE_DEFI, draft_id="defi-1-2") -> Draft:
    return Draft(
        id=draft_id,
        source=source,
        guild_id="9",
        submitter_id=MEMBER_ID,
        title="Grief",
        authors=["Mahé"],
        types=["Défi"],
        defi="Défi 12 : Questionnaire Personnage",
        link="https://discord.com/channels/9/1/3",
        channel_id=1,
        message_id=3,
    )


async def _click(harness, action, draft_id, author_id=OWNER_ID):
    ctx = owner_ctx(f"confrerie_draft:{action}:{draft_id}", author_id)
    await ReviewMixin.on_draft_button.callback(harness, ctx)
    return ctx


async def test_only_the_owner_can_review():
    harness = Harness(FakeRepo(_draft()), FakeNotion())
    ctx = await _click(harness, "approve", "defi-1-2", author_id=MEMBER_ID)
    assert "propriétaire" in ctx.texts[0]
    assert harness.repo.status("defi-1-2") == STATUS_PENDING
    assert harness.notion_client.created == []


async def test_approval_creates_one_page_and_replies_in_the_thread():
    harness = Harness(FakeRepo(_draft()), FakeNotion())
    ctx = await _click(harness, "approve", "defi-1-2")

    assert len(harness.notion_client.created) == 1
    assert harness.repo.status("defi-1-2") == STATUS_APPROVED
    edit = ctx.origin_edits[0]
    assert all(button.disabled for row in edit["components"] for button in row.components)
    reply = harness.thread.sent[0]
    assert "https://confrerie.notion.site/page" in reply.content
    assert reply.sent_with["reply_to"] == 3
    # The title comes from a member: the reply must not be able to ping @everyone.
    mentions = reply.sent_with["allowed_mentions"]
    assert mentions.parse == [] and mentions.replied_user is True

    # A second click (or a click on a stale copy of the message) is a no-op.
    again = await _click(harness, "approve", "defi-1-2")
    assert "déjà été traitée" in again.texts[0]
    assert len(harness.notion_client.created) == 1


async def test_notion_failure_puts_the_draft_back_up_for_review():
    harness = Harness(FakeRepo(_draft()), FakeNotion(fail=True))
    ctx = await _click(harness, "approve", "defi-1-2")
    assert harness.repo.status("defi-1-2") == STATUS_PENDING
    assert ctx.origin_edits == []
    assert "réessaie" in ctx.texts[0]


async def test_rejected_demande_tells_the_member():
    draft_id = demande_draft_id()
    harness = Harness(FakeRepo(_draft(SOURCE_DEMANDE, draft_id)), FakeNotion())
    await _click(harness, "reject", draft_id)
    assert harness.repo.status(draft_id) == STATUS_REJECTED
    assert "pas été retenue" in harness.bot.users[MEMBER_ID].dms[0]
    assert harness.notion_client.created == []


async def test_edit_opens_a_prefilled_modal():
    harness = Harness(FakeRepo(_draft()), FakeNotion())
    ctx = await _click(harness, "edit", "defi-1-2")
    modal = ctx.modals[0]
    assert modal.custom_id == "confrerie_draft_edit:defi-1-2"
    assert harness.repo.status("defi-1-2") == STATUS_PENDING


async def test_submit_draft_dedupes_and_records_the_review_message(monkeypatch):
    harness = Harness(FakeRepo(), FakeNotion())

    class Sent:
        id = 55
        channel = type("C", (), {"id": 66})()

    async def fake_send(draft):
        return Sent()

    monkeypatch.setattr(harness, "_send_for_review", fake_send)
    assert await harness.submit_draft(_draft()) is True
    assert harness.repo.docs["defi-1-2"]["review_message_id"] == 55
    assert await harness.submit_draft(_draft()) is False


async def test_unreachable_owner_discards_the_draft_so_it_can_be_retried(monkeypatch):
    harness = Harness(FakeRepo(), FakeNotion())

    async def nobody(draft):
        return None

    monkeypatch.setattr(harness, "_send_for_review", nobody)
    assert await harness.submit_draft(_draft()) is False
    assert harness.repo.docs == {}


def test_drafts_read_back_from_mongo_are_timezone_aware():
    from datetime import datetime

    doc = _draft().to_doc()
    doc["created_at"] = datetime(2026, 9, 28, 12, 0)  # Motor returns naive UTC
    assert Draft.from_doc(doc).created_at.tzinfo is not None


def test_button_custom_ids_fit_discord_limit():
    draft = _draft(SOURCE_DEMANDE, demande_draft_id())
    ids = [b.custom_id for row in review_buttons(draft) for b in row.components]
    assert len(ids) == 4
    assert all(len(i) <= 100 for i in ids)
