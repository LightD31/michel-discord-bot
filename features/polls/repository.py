"""MongoDB I/O for the anonymous and ranked polls (a public poll is Discord's own)."""

from datetime import datetime

import pymongo
from bson import ObjectId

from features.polls.models import Poll
from src.core.db import GuildRepository, IndexSpec, translates_db_errors
from src.core.logging import init_logger

logger = init_logger(__name__)

COLLECTION = "polls"


class PollRepository(GuildRepository):
    """Per-guild store for button-based polls."""

    COLLECTION = COLLECTION

    def indexes(self) -> list[IndexSpec]:
        return [
            ("", [("message_id", pymongo.ASCENDING)], {"name": "message_id_idx", "unique": True}),
            (
                "",
                [("closed", pymongo.ASCENDING), ("closes_at", pymongo.ASCENDING)],
                {"name": "closes_at_idx"},
            ),
        ]

    @staticmethod
    def _doc_to_poll(doc: dict) -> Poll:
        doc = dict(doc)
        if "_id" in doc:
            doc["_id"] = str(doc["_id"])
        return Poll(**doc)

    @translates_db_errors
    async def add(self, poll: Poll) -> str:
        result = await self._col().insert_one(poll.model_dump(exclude={"id"}))
        return str(result.inserted_id)

    @translates_db_errors
    async def list_open(self) -> list[Poll]:
        """The polls still open, soonest to close first (one with no end last)."""
        cursor = (
            self._col()
            .find({"closed": False})
            .sort([("closes_at", pymongo.ASCENDING), ("_id", pymongo.ASCENDING)])
        )
        polls = [self._doc_to_poll(d) for d in await cursor.to_list()]
        # MongoDB sorts a missing closes_at first; an open-ended poll goes last.
        return [p for p in polls if p.closes_at] + [p for p in polls if not p.closes_at]

    @translates_db_errors
    async def get_by_message(self, message_id: str) -> Poll | None:
        doc = await self._col().find_one({"message_id": str(message_id)})
        return self._doc_to_poll(doc) if doc else None

    @staticmethod
    def _vote_field(user_id: str) -> str:
        # A Discord id (digits only), so safe to put in a field path.
        if not str(user_id).isdigit():
            raise ValueError(f"not a Discord id: {user_id!r}")
        return f"votes.{user_id}"

    @translates_db_errors
    async def set_vote(self, poll_id: str, user_id: str, ranking: list[int]) -> Poll | None:
        """Replace *user_id*'s vote while the poll is open; the updated poll, else ``None``."""
        doc = await self._col().find_one_and_update(
            {"_id": ObjectId(poll_id), "closed": False},
            {"$set": {self._vote_field(user_id): ranking}},
            return_document=pymongo.ReturnDocument.AFTER,
        )
        return self._doc_to_poll(doc) if doc else None

    @translates_db_errors
    async def add_to_ranking(self, poll_id: str, user_id: str, option: int) -> Poll | None:
        """Append *option* to *user_id*'s ranking unless it's in it already.

        One pipeline update, only while the poll is open, returning the updated
        poll (``None`` once it is closed). Reading the ranking, extending it and
        writing it back lost a rank to two quick clicks, and accepted a vote
        after the poll closed.
        """
        field = self._vote_field(user_id)
        current = {"$ifNull": [f"${field}", []]}
        doc = await self._col().find_one_and_update(
            {"_id": ObjectId(poll_id), "closed": False},
            [
                {
                    "$set": {
                        field: {
                            "$cond": [
                                {"$in": [option, current]},
                                current,
                                {"$concatArrays": [current, [option]]},
                            ]
                        }
                    }
                }
            ],
            return_document=pymongo.ReturnDocument.AFTER,
        )
        return self._doc_to_poll(doc) if doc else None

    @translates_db_errors
    async def clear_vote(self, poll_id: str, user_id: str) -> Poll | None:
        """Withdraw *user_id*'s vote while the poll is open; the updated poll, else ``None``."""
        doc = await self._col().find_one_and_update(
            {"_id": ObjectId(poll_id), "closed": False},
            {"$unset": {self._vote_field(user_id): ""}},
            return_document=pymongo.ReturnDocument.AFTER,
        )
        return self._doc_to_poll(doc) if doc else None

    @translates_db_errors
    async def list_due(self, now: datetime) -> list[Poll]:
        cursor = self._col().find({"closed": False, "closes_at": {"$ne": None, "$lte": now}})
        return [self._doc_to_poll(d) for d in await cursor.to_list()]

    @translates_db_errors
    async def edit(
        self, poll_id: str, author_id: str, question: str, options: list[str] | None = None
    ) -> Poll | None:
        """The author's edit of an open poll ("✏️ Modifier"); the updated poll, else ``None``.

        The options change only while nobody has voted (votes point at an
        option's place): with *options*, a poll someone voted on meanwhile is
        left as it was and ``None`` comes back.
        """
        query: dict = {"_id": ObjectId(poll_id), "author_id": str(author_id), "closed": False}
        change: dict = {"question": question}
        if options is not None:
            query["votes"] = {}
            change["options"] = options
        doc = await self._col().find_one_and_update(
            query, {"$set": change}, return_document=pymongo.ReturnDocument.AFTER
        )
        return self._doc_to_poll(doc) if doc else None

    @translates_db_errors
    async def mark_closed(self, poll_id: str) -> None:
        await self._col().update_one({"_id": ObjectId(poll_id)}, {"$set": {"closed": True}})
