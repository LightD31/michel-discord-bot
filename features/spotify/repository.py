"""MongoDB I/O for the Spotify feature — the playlist, its copies, votes, and reminders.

One thin async method per persistence operation used by the Spotify
extension. Collections live in each guild's database:

- ``playlistItemsFull`` — the playlist itself (``songs.py``); every service copies it.
- ``playlist_removed``  — when each song that left the playlist did.
- ``votes``             — daily keep/remove poll archive (one doc per track).
- ``vote_infos``        — pointer to the current poll, and the server's streak of votes
  in a row (``streak.py``; single ``current`` doc).
- ``snapshot``          — the playlist's total duration / length, as the recap last showed them.
- ``reminders``         — vote reminder times and subscribed user ids.
- ``addwithvotes``      — pending add-with-vote polls.
- ``mirror_state``      — per service (Spotify, YouTube, Deezer), the copy kept there.
- ``mirror_tracks``     — per service (not Spotify) and song, the service's id for it.
"""

from collections.abc import Collection, Mapping
from datetime import datetime
from typing import Any

from pymongo import DESCENDING, DeleteMany, ReturnDocument, UpdateOne

from src.core.db import GuildRepository, translates_db_errors

PLAYLIST_COLLECTION = "playlistItemsFull"
REMOVED_COLLECTION = "playlist_removed"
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
    async def save_reminders(self, changed: dict[str, list[int]], gone: list[str]) -> None:
        """Set who is reminded at each time of *changed*, and drop the times *gone*.

        In that order: stopped halfway, a member moved to the next day is
        reminded twice, never forgotten.
        """
        await self._col(REMINDERS_COLLECTION).bulk_write(
            [
                *(
                    UpdateOne({"_id": at}, {"$set": {"user_ids": ids}}, upsert=True)
                    for at, ids in changed.items()
                ),
                DeleteMany({"_id": {"$in": gone}}),
            ]
        )

    # --- playlistItemsFull -------------------------------------------------

    @translates_db_errors
    async def playlist_track_ids(self) -> list[str]:
        """Return the ``_id`` of every song of the playlist."""
        return await self._col(PLAYLIST_COLLECTION).distinct("_id")

    @translates_db_errors
    async def add_playlist_item(self, song: dict[str, Any]) -> bool:
        """Add *song* unless its ``_id`` is already there; return whether it was added.

        A song can join by several paths (``/musique ajouter``, a won add-with-vote
        poll, someone adding it on Spotify), so a second add is a no-op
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
    async def remove_playlist_item(self, song_id: str, at: datetime) -> dict[str, Any] | None:
        """Take a song out of the playlist; its document, ``None`` when it wasn't there.

        The date is written first: a copy read in between doesn't take the song
        for one someone just added.
        """
        await self._col(REMOVED_COLLECTION).update_one(
            {"_id": song_id}, {"$set": {"at": at}}, upsert=True
        )
        return await self._col(PLAYLIST_COLLECTION).find_one_and_delete({"_id": song_id})

    @translates_db_errors
    async def removed_songs(self) -> dict[str, datetime]:
        """When each song that left the playlist did (one added again may still be there)."""
        return {doc["_id"]: doc["at"] async for doc in self._col(REMOVED_COLLECTION).find({})}

    @translates_db_errors
    async def record_past_removals(self, song_ids: Collection[str], at: datetime) -> None:
        """Date the removals from before the dates were kept; a known date stays."""
        await self._col(REMOVED_COLLECTION).bulk_write(
            [
                UpdateOne({"_id": song_id}, {"$setOnInsert": {"at": at}}, upsert=True)
                for song_id in song_ids
            ]
        )

    @translates_db_errors
    async def postpone_removals(self, song_ids: Collection[str], at: datetime) -> None:
        """The bot itself put these on a copy until *at*: only later is someone adding them."""
        await self._col(REMOVED_COLLECTION).update_many(
            {"_id": {"$in": list(song_ids)}}, {"$max": {"at": at}}
        )

    @translates_db_errors
    async def set_playlist_images(self, images: Mapping[str, str]) -> None:
        """Keep the cover of songs stored before it was kept."""
        await self._col(PLAYLIST_COLLECTION).bulk_write(
            [
                UpdateOne({"_id": song_id, "image": {"$exists": False}}, {"$set": {"image": url}})
                for song_id, url in images.items()
            ]
        )

    @translates_db_errors
    async def set_french_ids(self, french: Mapping[str, str | None]) -> None:
        """Keep each song's id in France, or forget it (``None``: it is the song's own)."""
        await self._col(PLAYLIST_COLLECTION).bulk_write(
            [
                UpdateOne(
                    {"_id": song_id},
                    {"$set": {"id_fr": id_fr}} if id_fr else {"$unset": {"id_fr": ""}},
                )
                for song_id, id_fr in french.items()
            ]
        )

    @translates_db_errors
    async def song_known_as(self, track_id: str) -> dict[str, Any] | None:
        """The playlist's song with this Spotify id, its own or its French one."""
        return await self._col(PLAYLIST_COLLECTION).find_one(
            {"$or": [{"_id": track_id}, {"id_fr": track_id}]}
        )

    @translates_db_errors
    async def playlist_totals(self) -> tuple[int, int]:
        """How many songs the playlist has, and their length in milliseconds."""
        pipeline = [{"$group": {"_id": None, "songs": {"$sum": 1}, "ms": {"$sum": "$duration_ms"}}}]
        rows = await (await self._col(PLAYLIST_COLLECTION).aggregate(pipeline)).to_list()
        return (rows[0]["songs"], rows[0]["ms"]) if rows else (0, 0)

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
    async def keep_first_voters(self, track_id: str) -> None:
        """Note who voted before the vote's first extension; a second call changes nothing."""
        voters = {"$map": {"input": {"$objectToArray": "$votes"}, "in": "$$this.k"}}
        await self._col(VOTES_COLLECTION).update_one(
            {"_id": track_id, "first_voters": {"$exists": False}},
            [{"$set": {"first_voters": voters}}],
        )

    @translates_db_errors
    async def votes_in_a_row(self, user_id: str) -> int:
        """How many of the latest daily votes *user_id* took part in, in time.

        An extended vote counts for those who voted by its first evening
        (``first_voters``) and stops the count of anyone else, even if they
        voted since. A vote never extended nor closed (still open, or its song
        left the playlist) isn't held against those who didn't vote.
        """
        if not user_id.isdigit():
            raise ValueError(f"not a Discord id: {user_id!r}")
        cursor = (
            self._col(VOTES_COLLECTION)
            .find({}, {"state": 1, "first_voters": 1, f"votes.{user_id}": 1})
            .sort("date", DESCENDING)
        )
        streak = 0
        async for doc in cursor:
            first_voters = doc.get("first_voters")
            voted = bool((doc.get("votes") or {}).get(user_id))
            if voted and (first_voters is None or user_id in first_voters):
                streak += 1
            elif doc.get("state") or first_voters is not None:
                break
        return streak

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
                "$unset": {
                    "synced": "",
                    "checked_at": "",
                    "version": "",
                    "placed": "",
                    "puts": "",
                    "suspect": "",
                },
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
    async def mark_mirror_synced(
        self, service: str, digest: str, at: datetime, *, version: str | None, placed: list[str]
    ) -> None:
        """The copy matched the playlist named by *digest* at *at*, with *placed* in it."""
        await self._col(MIRROR_STATE_COLLECTION).update_one(
            {"_id": service},
            {
                "$set": {
                    "synced": digest,
                    "checked_at": at,
                    "version": version,
                    "placed": placed,
                },
                "$unset": {"last_error": "", "suspect": ""},
            },
        )

    @translates_db_errors
    async def suspect_mirror_loss(self, service: str, placed: int) -> None:
        """The copy lost many songs at once: believed if the next run still reads *placed*."""
        await self._col(MIRROR_STATE_COLLECTION).update_one(
            {"_id": service}, {"$set": {"suspect": placed}}
        )

    @translates_db_errors
    async def record_mirror_puts(
        self, service: str, put: Mapping[str, int], seen: Collection[str], at: datetime
    ) -> None:
        """Count the times each track was *put* on the copy without showing; forget those *seen*."""
        update: dict[str, Any] = {}
        if put:
            update["$set"] = {f"puts.{target}": {"n": n, "at": at} for target, n in put.items()}
        forget = {f"puts.{target}": "" for target in seen if target not in put}
        if forget:
            update["$unset"] = forget
        if update:
            await self._col(MIRROR_STATE_COLLECTION).update_one({"_id": service}, update)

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
        """Each song searched on *service*, by its id in the playlist."""
        return {
            doc["spotify_id"]: doc
            async for doc in self._col(MIRROR_TRACKS_COLLECTION).find({"service": service})
        }

    @translates_db_errors
    async def save_mirror_match(
        self, service: str, track: Any, target_id: str | None, retry_at: datetime | None
    ) -> None:
        """Record what the search for *track* (a ``MirrorTrack``) found on *service*.

        One upsert per song, keyed by service and song id: a second search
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
