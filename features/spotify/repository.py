"""MongoDB I/O for the Spotify feature — playlist mirror, votes, and reminders.

One thin async method per persistence operation used by the Spotify
extension. Collections live in each guild's database:

- ``playlistItemsFull`` — mirror of the live Spotify playlist tracks.
- ``votes``             — daily keep/remove poll archive (one doc per track).
- ``vote_infos``        — pointer to the current poll (single ``current`` doc).
- ``snapshot``          — playlist snapshot id / total duration / length.
- ``reminders``         — vote reminder times and subscribed user ids.
- ``addwithvotes``      — pending add-with-vote polls.
- ``mirror_state``      — per service (YouTube, Deezer), the playlist copied to.
- ``mirror_tracks``     — per service and Spotify track, the service's id for it.
"""

from datetime import datetime
from typing import Any

from pymongo import ReturnDocument

from src.core.db import GuildRepository, translates_db_errors

PLAYLIST_COLLECTION = "playlistItemsFull"
VOTES_COLLECTION = "votes"
VOTE_INFOS_COLLECTION = "vote_infos"
SNAPSHOT_COLLECTION = "snapshot"
REMINDERS_COLLECTION = "reminders"
ADDWITHVOTES_COLLECTION = "addwithvotes"
MIRROR_STATE_COLLECTION = "mirror_state"
MIRROR_TRACKS_COLLECTION = "mirror_tracks"


class SpotifyRepository(GuildRepository):
    """Per-guild MongoDB store backing the Spotify extension."""

    # --- vote_infos ----------------------------------------------------

    @translates_db_errors
    async def get_vote_infos(self) -> dict[str, Any] | None:
        """Return the raw ``current`` vote-infos document, if any."""
        return await self._col(VOTE_INFOS_COLLECTION).find_one({"_id": "current"})

    @translates_db_errors
    async def save_vote_infos(self, vote_infos: dict[str, Any]) -> None:
        await self._col(VOTE_INFOS_COLLECTION).update_one(
            {"_id": "current"}, {"$set": vote_infos}, upsert=True
        )

    # --- snapshot --------------------------------------------------------

    @translates_db_errors
    async def get_snapshot(self) -> dict[str, Any] | None:
        """Return the raw ``current`` snapshot document, if any."""
        return await self._col(SNAPSHOT_COLLECTION).find_one({"_id": "current"})

    @translates_db_errors
    async def save_snapshot(self, snapshot: dict[str, Any]) -> None:
        await self._col(SNAPSHOT_COLLECTION).update_one(
            {"_id": "current"}, {"$set": snapshot}, upsert=True
        )

    # --- reminders -------------------------------------------------------

    @translates_db_errors
    async def list_reminders(self) -> list[dict[str, Any]]:
        """Return every reminder document."""
        return [doc async for doc in self._col(REMINDERS_COLLECTION).find()]

    @translates_db_errors
    async def replace_reminders(self, docs: list[dict[str, Any]]) -> None:
        """Wipe the reminders collection and insert the given documents."""
        col = self._col(REMINDERS_COLLECTION)
        await col.delete_many({})
        for doc in docs:
            await col.insert_one(doc)

    # --- playlistItemsFull -------------------------------------------------

    @translates_db_errors
    async def playlist_track_ids(self) -> list[str]:
        """Return the distinct ``_id`` values of the mirrored playlist."""
        return await self._col(PLAYLIST_COLLECTION).distinct("_id")

    @translates_db_errors
    async def add_playlist_item(self, song: dict[str, Any]) -> bool:
        """Mirror *song* unless its ``_id`` is already there; return whether it was added.

        A track can reach the mirror by several paths (``/musique ajouter``, a won
        add-with-vote poll, the playlist sync), so a second add is a no-op
        rather than a duplicate-key error.
        """
        fields = {k: v for k, v in song.items() if k != "_id"}
        result = await self._col(PLAYLIST_COLLECTION).update_one(
            {"_id": song["_id"]}, {"$setOnInsert": fields}, upsert=True
        )
        return result.upserted_id is not None

    @translates_db_errors
    async def set_playlist_isrc(self, track_id: str, isrc: str) -> None:
        """Keep the ISRC of a track stored before it was kept (it never changes)."""
        await self._col(PLAYLIST_COLLECTION).update_one(
            {"_id": track_id, "isrc": {"$exists": False}}, {"$set": {"isrc": isrc}}
        )

    @translates_db_errors
    async def get_playlist_item(self, track_id: str) -> dict[str, Any] | None:
        return await self._col(PLAYLIST_COLLECTION).find_one({"_id": track_id})

    @translates_db_errors
    async def pop_playlist_item(self, track_id: str) -> dict[str, Any] | None:
        """Delete a playlist item and return the removed document."""
        return await self._col(PLAYLIST_COLLECTION).find_one_and_delete({"_id": track_id})

    @translates_db_errors
    async def delete_playlist_item(self, track_id: str) -> None:
        await self._col(PLAYLIST_COLLECTION).delete_one({"_id": track_id})

    @translates_db_errors
    async def find_playlist_items(self, query: dict[str, Any]) -> dict[str, dict[str, Any]]:
        """Return playlist documents matching ``query``, keyed by ``_id``."""
        return {item["_id"]: item async for item in self._col(PLAYLIST_COLLECTION).find(query)}

    @translates_db_errors
    async def added_by_counts(self) -> dict[str, int]:
        """Return how many mirrored playlist tracks each ``added_by`` value holds."""
        pipeline = [{"$group": {"_id": "$added_by", "count": {"$sum": 1}}}]
        rows = await (await self._col(PLAYLIST_COLLECTION).aggregate(pipeline)).to_list()
        return {str(row["_id"]): row["count"] for row in rows if row["_id"]}

    @translates_db_errors
    async def reattribute_added_by(self, aliases: dict[str, str]) -> int:
        """Rewrite ``added_by`` from each key of *aliases* to its value.

        Applies to the playlist mirror and the vote archive alike. Returns the
        number of documents changed.
        """
        changed = 0
        for old, new in aliases.items():
            for name in (PLAYLIST_COLLECTION, VOTES_COLLECTION):
                result = await self._col(name).update_many(
                    {"added_by": old}, {"$set": {"added_by": new}}
                )
                changed += result.modified_count
        return changed

    # --- votes -------------------------------------------------------------

    @translates_db_errors
    async def get_votes_doc(self, track_id: str) -> dict[str, Any] | None:
        return await self._col(VOTES_COLLECTION).find_one({"_id": track_id})

    @translates_db_errors
    async def voted_track_ids(self) -> list[str]:
        """Return the distinct ``_id`` values of tracks already polled."""
        return await self._col(VOTES_COLLECTION).distinct("_id")

    @translates_db_errors
    async def find_vote_docs(self, query: dict[str, Any]) -> dict[str, dict[str, Any]]:
        """Return vote documents matching ``query``, keyed by ``_id``."""
        return {item["_id"]: item async for item in self._col(VOTES_COLLECTION).find(query)}

    @translates_db_errors
    async def init_vote_doc(self, track_id: str, fields: dict[str, Any]) -> None:
        """Upsert the vote document opened for a new daily poll."""
        await self._col(VOTES_COLLECTION).update_one(
            {"_id": track_id}, {"$set": fields}, upsert=True
        )

    @translates_db_errors
    async def set_vote_state(self, track_id: str, state: str) -> dict[str, Any] | None:
        """Mark a closed poll as kept/removed; returns the pre-update document."""
        return await self._col(VOTES_COLLECTION).find_one_and_update(
            {"_id": track_id}, {"$set": {"state": state}}
        )

    @translates_db_errors
    async def record_vote(self, track_id: str, user_id: str, vote: str) -> dict[str, Any] | None:
        """Set a user's vote and return the updated document."""
        return await self._col(VOTES_COLLECTION).find_one_and_update(
            {"_id": track_id},
            {"$set": {f"votes.{user_id}": vote}},
            upsert=True,
            return_document=ReturnDocument.AFTER,
        )

    @translates_db_errors
    async def remove_vote(self, track_id: str, user_id: str) -> dict[str, Any] | None:
        """Unset a user's vote and return the updated document."""
        return await self._col(VOTES_COLLECTION).find_one_and_update(
            {"_id": track_id},
            {"$unset": {f"votes.{user_id}": ""}},
            return_document=ReturnDocument.AFTER,
        )

    # --- addwithvotes --------------------------------------------------------

    @translates_db_errors
    async def load_addwithvote_data(self) -> dict[str, dict[str, Any]]:
        """Return all pending add-with-vote entries keyed by song id (sans ``_id``)."""
        data: dict[str, dict[str, Any]] = {}
        async for doc in self._col(ADDWITHVOTES_COLLECTION).find():
            song_id = doc["_id"]
            data[song_id] = {k: v for k, v in doc.items() if k != "_id"}
        return data

    @translates_db_errors
    async def open_addwithvote(self, song_id: str, poll: dict[str, Any]) -> bool:
        """Store a new add-with-vote poll; ``False`` when one is already open for *song_id*.

        One insert for one poll: rewriting every open poll from a copy read
        earlier lost the votes cast meanwhile, and resurrected a poll the
        hourly sweep had just closed.
        """
        result = await self._col(ADDWITHVOTES_COLLECTION).update_one(
            {"_id": song_id}, {"$setOnInsert": poll}, upsert=True
        )
        return result.upserted_id is not None

    @translates_db_errors
    async def get_addwithvote_doc(self, song_id: str) -> dict[str, Any] | None:
        return await self._col(ADDWITHVOTES_COLLECTION).find_one({"_id": song_id})

    @translates_db_errors
    async def delete_addwithvote(self, song_id: str) -> None:
        """Remove a closed add-with-vote poll."""
        await self._col(ADDWITHVOTES_COLLECTION).delete_one({"_id": song_id})

    @translates_db_errors
    async def save_addwithvote_vote(
        self, author_id: str, vote: str | None, song_id: str
    ) -> dict[str, Any] | None:
        """Set (or, with ``vote=None``, withdraw) *author_id*'s vote on one poll.

        Returns the updated poll, ``None`` when it is closed. *author_id* is a
        Discord id (digits only), so it is safe in a field path.
        """
        if not author_id.isdigit():
            raise ValueError(f"not a Discord id: {author_id!r}")
        field = f"votes.{author_id}"
        update = {"$unset": {field: ""}} if vote is None else {"$set": {field: vote}}
        return await self._col(ADDWITHVOTES_COLLECTION).find_one_and_update(
            {"_id": song_id}, update, return_document=ReturnDocument.AFTER
        )

    # --- mirror_state / mirror_tracks (features/spotify/mirror.py) -------------

    @translates_db_errors
    async def mirror_state(self, service: str) -> dict[str, Any] | None:
        """What the bot knows of its copy of the playlist on *service*."""
        return await self._col(MIRROR_STATE_COLLECTION).find_one({"_id": service})

    @translates_db_errors
    async def set_mirror_playlist(
        self, service: str, account_id: str, account_name: str, playlist_id: str
    ) -> None:
        """Record the playlist made on *account_id*: the next run fills it."""
        await self._col(MIRROR_STATE_COLLECTION).update_one(
            {"_id": service},
            {
                "$set": {
                    "account_id": account_id,
                    "account_name": account_name,
                    "playlist_id": playlist_id,
                },
                "$unset": {"synced": "", "checked_at": ""},
            },
            upsert=True,
        )

    @translates_db_errors
    async def set_mirror_account_name(self, service: str, account_name: str) -> None:
        await self._col(MIRROR_STATE_COLLECTION).update_one(
            {"_id": service}, {"$set": {"account_name": account_name}}
        )

    @translates_db_errors
    async def forget_mirror_playlist(self, service: str, playlist_id: str) -> None:
        """Forget *playlist_id* (deleted on the service), unless another one replaced it."""
        await self._col(MIRROR_STATE_COLLECTION).update_one(
            {"_id": service, "playlist_id": playlist_id},
            {"$unset": {"playlist_id": "", "synced": "", "checked_at": ""}},
        )

    @translates_db_errors
    async def pause_mirror(self, service: str, until: datetime) -> None:
        """No run on *service* before *until* (its quota is spent)."""
        await self._col(MIRROR_STATE_COLLECTION).update_one(
            {"_id": service}, {"$set": {"paused_until": until}}, upsert=True
        )

    @translates_db_errors
    async def mark_mirror_synced(self, service: str, digest: str, at: datetime) -> None:
        """The copy matched the playlist named by *digest* at *at*."""
        await self._col(MIRROR_STATE_COLLECTION).update_one(
            {"_id": service},
            {"$set": {"synced": digest, "checked_at": at}, "$unset": {"last_error": ""}},
        )

    @translates_db_errors
    async def record_mirror_error(self, service: str, message: str, at: datetime) -> None:
        """Why the last run on *service* failed, for the dashboard."""
        await self._col(MIRROR_STATE_COLLECTION).update_one(
            {"_id": service},
            {"$set": {"last_error": {"message": message[:300], "at": at}}},
            upsert=True,
        )

    @translates_db_errors
    async def set_mirror_login_ended(self, service: str, at: datetime, *, told: bool) -> None:
        """*service* refuses the account's login since *at*; whether the server was told."""
        await self._col(MIRROR_STATE_COLLECTION).update_one(
            {"_id": service}, {"$set": {"login_ended": {"at": at, "told": told}}}
        )

    @translates_db_errors
    async def clear_mirror_login_ended(self, service: str) -> None:
        """*service* accepts the account's login (again)."""
        await self._col(MIRROR_STATE_COLLECTION).update_one(
            {"_id": service, "login_ended": {"$exists": True}}, {"$unset": {"login_ended": ""}}
        )

    @translates_db_errors
    async def mirror_matches(self, service: str) -> dict[str, dict[str, Any]]:
        """Each Spotify track searched on *service*, by Spotify id."""
        return {
            doc["spotify_id"]: doc
            async for doc in self._col(MIRROR_TRACKS_COLLECTION).find({"service": service})
        }

    @translates_db_errors
    async def save_mirror_match(
        self, service: str, track: Any, target_id: str | None, retry_at: datetime | None
    ) -> None:
        """Record what the search for *track* (a ``MirrorTrack``) found on *service*.

        One upsert per track, keyed by service and Spotify id: a second search
        overwrites the first.
        """
        await self._col(MIRROR_TRACKS_COLLECTION).update_one(
            {"_id": f"{service}:{track.spotify_id}"},
            {
                "$set": {
                    "service": service,
                    "spotify_id": track.spotify_id,
                    "target_id": target_id,
                    "retry_at": retry_at,
                    "name": track.name,
                    "artists": list(track.artists),
                },
                "$inc": {"searches": 1},
            },
            upsert=True,
        )

    @translates_db_errors
    async def set_manual_mirror_match(
        self, service: str, track: Any, target_id: str | None
    ) -> None:
        """An admin's choice for *track* (a ``MirrorTrack``) on *service*; ``None``: not there.

        One pipeline update: the match it replaces joins ``retired``, so the next
        run removes it from the copy, and the choice is never searched again.
        """
        previous = {"$ifNull": ["$target_id", None]}
        await self._col(MIRROR_TRACKS_COLLECTION).update_one(
            {"_id": f"{service}:{track.spotify_id}"},
            [
                {
                    "$set": {
                        "retired": {
                            "$setUnion": [
                                {"$ifNull": ["$retired", []]},
                                {
                                    "$cond": [
                                        {
                                            "$and": [
                                                {"$ne": [previous, None]},
                                                {"$ne": [previous, target_id]},
                                            ]
                                        },
                                        [previous],
                                        [],
                                    ]
                                },
                            ]
                        },
                    }
                },
                {
                    "$set": {
                        "service": service,
                        "spotify_id": track.spotify_id,
                        "target_id": target_id,
                        "retry_at": None,
                        "manual": True,
                        "name": track.name,
                        "artists": list(track.artists),
                    }
                },
            ],
            upsert=True,
        )

    @translates_db_errors
    async def mark_mirror_stale(self, service: str) -> None:
        """The copy on *service* is read again at the next run (a match changed)."""
        await self._col(MIRROR_STATE_COLLECTION).update_one(
            {"_id": service}, {"$unset": {"synced": ""}}
        )
