"""The playlist in memory: ``SpotifyRepository``'s methods the copies and commands use."""

from __future__ import annotations

from datetime import datetime
from typing import Any


class CopyStore:
    """``SpotifyRepository``'s mirror methods, in memory."""

    def __init__(self, state: dict[str, Any] | None = None) -> None:
        self.state: dict[str, Any] = dict(state or {})
        self.matches: dict[str, dict[str, Any]] = {}
        self.removed: dict[str, datetime] = {}

    async def mirror_state(self, service):
        return dict(self.state) if self.state else None

    async def set_mirror_playlist(self, service, account_id, account_name, playlist_id):
        self.state.update(account_id=account_id, account_name=account_name)
        self.state["playlist_id"] = playlist_id
        for name in ("synced", "checked_at", "version", "placed", "puts", "suspect"):
            self.state.pop(name, None)

    async def set_mirror_account_name(self, service, account_name):
        self.state["account_name"] = account_name

    async def forget_mirror_playlist(self, service, playlist_id):
        if self.state.get("playlist_id") == playlist_id:
            del self.state["playlist_id"]

    async def pause_mirror(self, service, until):
        self.state["paused_until"] = until

    async def mark_mirror_synced(self, service, digest, at, *, version, placed):
        self.state.update(synced=digest, checked_at=at, version=version, placed=placed)
        self.state.pop("suspect", None)

    async def suspect_mirror_loss(self, service, placed):
        self.state["suspect"] = placed

    async def record_mirror_puts(self, service, put, seen, at):
        puts = self.state.setdefault("puts", {})
        for song_id in seen:
            puts.pop(song_id, None)
        puts.update({song_id: {"n": n, "at": at} for song_id, n in put.items()})

    async def removed_songs(self):
        return dict(self.removed)

    async def record_past_removals(self, song_ids, at):
        for song_id in song_ids:
            self.removed.setdefault(song_id, at)

    async def postpone_removals(self, song_ids, at):
        for song_id in song_ids:
            if song_id in self.removed:
                self.removed[song_id] = max(self.removed[song_id], at)

    async def mirror_matches(self, service):
        return {k: dict(v) for k, v in self.matches.items()}

    async def save_mirror_match(self, service, track, target_id, retry_at):
        self.matches[track.spotify_id] = {"target_id": target_id, "retry_at": retry_at}


class MemoryPlaylist:
    """A server's songs, with one :class:`CopyStore` per service."""

    def __init__(self, *songs: dict[str, Any]) -> None:
        self.songs = {song["_id"]: dict(song) for song in songs}
        self.removed: dict[str, datetime] = {}
        self.stores: dict[str, CopyStore] = {}
        self.votes: dict[str, dict[str, Any]] = {}
        self.errors: list[tuple[str, str]] = []

    def on(self, service: str) -> CopyStore:
        store = self.stores.setdefault(service, CopyStore())
        store.removed = self.removed
        return store

    async def find_playlist_items(self, query):
        return {k: dict(v) for k, v in self.songs.items()}

    async def find_vote_docs(self, query):
        return dict(self.votes)

    async def get_playlist_item(self, song_id):
        return self.songs.get(song_id)

    async def get_votes_doc(self, song_id):
        return self.votes.get(song_id)

    async def add_playlist_item(self, song):
        if song["_id"] in self.songs:
            return False
        self.songs[song["_id"]] = dict(song)
        return True

    async def remove_playlist_item(self, song_id, at):
        self.removed[song_id] = at
        return self.songs.pop(song_id, None)

    async def playlist_totals(self):
        return len(self.songs), sum(s.get("duration_ms", 0) for s in self.songs.values())

    async def set_playlist_images(self, images):
        for song_id, url in images.items():
            if song_id in self.songs:
                self.songs[song_id].setdefault("image", url)

    async def set_french_ids(self, french):
        for song_id, id_fr in french.items():
            self.songs[song_id].pop("id_fr", None)
            if id_fr:
                self.songs[song_id]["id_fr"] = id_fr

    async def song_known_as(self, track_id):
        found = (s for s in self.songs.values() if track_id in (s["_id"], s.get("id_fr")))
        return next(found, None)

    async def save_snapshot(self, snapshot):
        self.snapshot = dict(snapshot)

    async def record_mirror_error(self, service, message, at):
        self.errors.append((service, message))

    async def removed_songs(self):
        return dict(self.removed)

    async def record_past_removals(self, song_ids, at):
        await self.on("").record_past_removals(song_ids, at)

    async def postpone_removals(self, song_ids, at):
        await self.on("").postpone_removals(song_ids, at)

    def __getattr__(self, name: str) -> Any:
        async def call(service, *args, **kwargs):
            return await getattr(self.on(service), name)(service, *args, **kwargs)

        if not hasattr(CopyStore, name):
            raise AttributeError(name)
        return call
