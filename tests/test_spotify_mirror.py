"""Copies of the Spotify playlist on YouTube and Deezer (features/spotify/mirror.py).

Matching a Spotify track to a search result, planning a run's changes, and a
run against an in-memory store and service.
"""

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from features.spotify.mirror import (
    FULL_CHECK_EVERY,
    MATCH_PER_RUN,
    RETRY_UNMATCHED,
    Candidate,
    MirrorTrack,
    PlaylistGone,
    PresentItem,
    QuotaExceeded,
    core_title,
    next_youtube_quota_reset,
    pick_match,
    plan_sync,
    score,
    sync_mirror,
    tracks_digest,
)

NOW = datetime(2026, 12, 17, 20, 0, tzinfo=UTC)
ONE_MORE_TIME = MirrorTrack("sp1", "One More Time", ("Daft Punk",), 320, "GBDUW0000053")


# --- Matching ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("title", "core"),
    [
        ("Bohemian Rhapsody - Remastered 2011", "bohemian rhapsody"),
        ("Tout va bien (feat. Naps & Ninho)", "tout va bien"),
        ("Balance ton quoi", "balance ton quoi"),
        ("Café [Official Video]", "cafe"),
    ],
)
def test_the_core_title_drops_what_names_a_version(title, core):
    assert core_title(title) == core


def test_the_catalogue_track_wins_over_an_upload():
    upload = Candidate(
        "u", "Daft Punk - One More Time (Lyrics)", ("Some Channel",), 321, video=True
    )
    song = Candidate("s", "One More Time", ("Daft Punk",), 320, official=True)
    assert pick_match(ONE_MORE_TIME, [upload, song]) == "s"


def test_an_artists_music_video_may_be_longer_than_the_track():
    clip = Candidate("v", "Formidable", ("Stromae",), 294, official=True, video=True)
    track = MirrorTrack("sp", "Formidable", ("Stromae",), 213)
    assert pick_match(track, [clip]) == "v"
    # Someone else's upload that long is another cut.
    upload = Candidate("u", "Stromae - Formidable", ("A fan",), 294, video=True)
    assert pick_match(track, [upload]) is None


@pytest.mark.parametrize(
    "title",
    [
        "One More Time (Live at Coachella)",
        "One More Time - Karaoke Version",
        "One More Time (Cover)",
        "One More Time (Dubdogz Remix)",
        "One More Time (Sped Up)",
    ],
)
def test_another_version_is_not_the_track(title):
    assert score(ONE_MORE_TIME, Candidate("x", title, ("Daft Punk",), 320, official=True)) is None


def test_a_version_the_spotify_track_names_is_fine():
    live = MirrorTrack("sp", "Alive 2007 - Live", ("Daft Punk",), 600)
    assert score(live, Candidate("x", "Alive 2007 (Live)", ("Daft Punk",), 601)) is not None


def test_another_artist_or_another_song_is_not_the_track():
    assert score(ONE_MORE_TIME, Candidate("x", "One More Time", ("Britney Spears",), 320)) is None
    assert score(ONE_MORE_TIME, Candidate("x", "Around the World", ("Daft Punk",), 320)) is None


def test_a_track_too_long_or_too_short_is_another_recording():
    assert score(ONE_MORE_TIME, Candidate("x", "One More Time", ("Daft Punk",), 600)) is None
    assert score(ONE_MORE_TIME, Candidate("x", "One More Time", ("Daft Punk",), None)) is not None


def test_accents_case_and_punctuation_dont_matter():
    track = MirrorTrack("sp", "À l'ombre", ("Angèle",), 200)
    assert pick_match(track, [Candidate("x", "A L'OMBRE", ("Angele",), 201)]) == "x"


def test_an_upload_naming_the_artist_in_its_title_is_kept_as_a_last_resort():
    upload = Candidate("u", "Daft Punk - One More Time", ("Random Uploader",), 322, video=True)
    assert pick_match(ONE_MORE_TIME, [upload]) == "u"


def test_a_lyrics_video_ranks_below_a_plain_upload():
    lyrics = Candidate("l", "Daft Punk - One More Time (Lyrics)", ("x",), 320, video=True)
    plain = Candidate("p", "Daft Punk - One More Time", ("y",), 320, video=True)
    assert pick_match(ONE_MORE_TIME, [lyrics, plain]) == "p"


def test_nothing_good_is_nothing():
    assert pick_match(ONE_MORE_TIME, []) is None
    assert pick_match(MirrorTrack("sp", "", ()), [Candidate("x", "Anything")]) is None


def test_a_track_from_the_playlist_mirror():
    track = MirrorTrack.from_playlist_item(
        {"_id": "abc", "name": "Song", "artists": ["A", None, "B"], "duration_ms": 201_499}
    )
    assert track == MirrorTrack("abc", "Song", ("A", "B"), 201, None)
    with_isrc = MirrorTrack.from_playlist_item({"_id": "abc", "isrc": "frum70902424"})
    assert with_isrc.isrc == "FRUM70902424"


# --- Planning -------------------------------------------------------------------


def items(*targets: str) -> list[PresentItem]:
    return [PresentItem(f"item-{i}", t) for i, t in enumerate(targets)]


def test_the_plan_adds_whats_missing_in_spotifys_order():
    plan = plan_sync(["a", "b", "c"], {"a": "A", "b": "B", "c": "C"}, items("B"), {"A", "B", "C"})
    assert plan.add == ["A", "C"] and plan.remove == []


def test_the_plan_removes_what_left_spotify_but_not_what_was_added_by_hand():
    present = items("A", "OLD", "MANUAL")
    plan = plan_sync(["a"], {"a": "A", "old": "OLD"}, present, {"A", "OLD"})
    assert plan.remove == [present[1]] and plan.add == []


def test_the_plan_removes_a_second_copy():
    present = items("A", "A")
    plan = plan_sync(["a"], {"a": "A"}, present, {"A"})
    assert plan.remove == [present[1]] and plan.add == []


def test_two_spotify_tracks_found_as_the_same_one_are_added_once():
    plan = plan_sync(["a", "b"], {"a": "X", "b": "X"}, [], {"X"})
    assert plan.add == ["X"]


def test_a_track_not_found_is_left_out():
    plan = plan_sync(["a", "b"], {"a": None, "b": "B"}, [], {"B"})
    assert plan.add == ["B"]


def test_the_digest_ignores_the_order():
    assert tracks_digest(["a", "b"]) == tracks_digest(["b", "a"]) != tracks_digest(["a"])


@pytest.mark.parametrize(
    ("now", "reset"),
    [
        # 20:00 UTC is noon in California (PST, UTC-8): midnight there is 08:00 UTC.
        (datetime(2026, 12, 17, 20, 0, tzinfo=UTC), datetime(2026, 12, 18, 8, 0, tzinfo=UTC)),
        # In summer (PDT, UTC-7), 07:30 UTC is still the day before there.
        (datetime(2026, 7, 1, 6, 30, tzinfo=UTC), datetime(2026, 7, 1, 7, 0, tzinfo=UTC)),
    ],
)
def test_youtubes_quota_starts_again_at_midnight_in_california(now, reset):
    assert next_youtube_quota_reset(now) == reset


# --- A run ---------------------------------------------------------------------------


class Store:
    """``SpotifyRepository``'s mirror methods, in memory."""

    def __init__(self, state: dict[str, Any] | None = None) -> None:
        self.state: dict[str, Any] = dict(state or {})
        self.matches: dict[str, dict[str, Any]] = {}

    async def mirror_state(self, service):
        return dict(self.state) if self.state else None

    async def set_mirror_playlist(self, service, account_id, account_name, playlist_id):
        self.state.update(account_id=account_id, account_name=account_name)
        self.state["playlist_id"] = playlist_id
        self.state.pop("synced", None)

    async def set_mirror_account_name(self, service, account_name):
        self.state["account_name"] = account_name

    async def forget_mirror_playlist(self, service, playlist_id):
        if self.state.get("playlist_id") == playlist_id:
            del self.state["playlist_id"]

    async def pause_mirror(self, service, until):
        self.state["paused_until"] = until

    async def mark_mirror_synced(self, service, digest, at):
        self.state.update(synced=digest, checked_at=at)

    async def mirror_matches(self, service):
        return {k: dict(v) for k, v in self.matches.items()}

    async def save_mirror_match(self, service, track, target_id, retry_at):
        self.matches[track.spotify_id] = {"target_id": target_id, "retry_at": retry_at}


class Service:
    """A service whose catalogue has a track per Spotify id, upper-cased."""

    service = "fake"
    max_writes = 10

    def __init__(self, *, missing=(), refused=(), account=("acc", "Compte")) -> None:
        self.playlists: dict[str, list[PresentItem]] = {}
        self.missing = set(missing)
        self.refused = set(refused)
        self.searched: list[str] = []
        self.acct = account
        self.quota_after: int | None = None
        self.writes = 0
        self.made = 0

    async def account(self):
        return self.acct

    async def create_playlist(self, title, description):
        self.made += 1
        playlist_id = f"pl{self.made}"
        self.playlists[playlist_id] = []
        self.created = (title, description)
        return playlist_id

    async def list_items(self, playlist_id):
        if playlist_id not in self.playlists:
            raise PlaylistGone(playlist_id)
        return list(self.playlists[playlist_id])

    async def find(self, track):
        self.searched.append(track.spotify_id)
        return None if track.spotify_id in self.missing else track.spotify_id.upper()

    def _write(self):
        self.writes += 1
        if self.quota_after is not None and self.writes > self.quota_after:
            raise QuotaExceeded(NOW + timedelta(hours=12))

    async def add(self, playlist_id, target_ids):
        refused = []
        for target in target_ids:
            if target in self.refused:
                refused.append(target)
                continue
            self._write()
            entries = self.playlists[playlist_id]
            entries.append(PresentItem(f"i{len(entries)}-{target}", target))
        return refused

    async def remove(self, playlist_id, items):
        for item in items:
            self._write()
            self.playlists[playlist_id].remove(item)

    def content(self, playlist_id="pl1"):
        return [item.target_id for item in self.playlists[playlist_id]]


def tracks(*ids: str) -> list[MirrorTrack]:
    return [MirrorTrack(i, i, ("artist",)) for i in ids]


async def title():
    return "Playlist du serveur"


async def run(store, service, ids, *, now=NOW, **kwargs):
    return await sync_mirror(
        store, service, tracks(*ids), now=now, title=title, description="Copie", **kwargs
    )


async def test_the_first_run_creates_the_playlist_and_fills_it():
    store, service = Store(), Service()
    report = await run(store, service, ["a", "b"])
    assert report.created and report.added == 2 and report.complete
    assert service.content() == ["A", "B"]
    assert service.created == ("Playlist du serveur", "Copie")
    assert store.state["account_id"] == "acc" and store.state["playlist_id"] == "pl1"


async def test_a_new_playlist_the_service_cant_read_yet_is_kept():
    class SlowService(Service):
        async def list_items(self, playlist_id):
            raise PlaylistGone(playlist_id)  # YouTube, just after the creation

    store, service = Store(), SlowService()
    report = await run(store, service, ["a", "b"])
    assert report.created and report.added == 2
    assert store.state["playlist_id"] == "pl1" and service.content() == ["A", "B"]


async def test_an_unchanged_playlist_costs_no_call_until_the_daily_check():
    store, service = Store(), Service()
    await run(store, service, ["a"])
    service.searched.clear()
    assert (await run(store, service, ["a"], now=NOW + timedelta(hours=1))).skipped == "à jour"
    # The daily check puts back what was removed by hand.
    service.playlists["pl1"].clear()
    report = await run(store, service, ["a"], now=NOW + FULL_CHECK_EVERY)
    assert report.added == 1 and service.content() == ["A"]
    assert service.searched == []  # known: not searched again


async def test_spotifys_changes_are_followed():
    store, service = Store(), Service()
    await run(store, service, ["a", "b"])
    service.playlists["pl1"].append(PresentItem("manual", "BYHAND"))
    report = await run(store, service, ["b", "c"])
    assert (report.added, report.removed) == (1, 1)
    assert service.content() == ["B", "BYHAND", "C"]


async def test_a_track_not_found_is_searched_again_a_week_later():
    store, service = Store(), Service(missing={"b"})
    report = await run(store, service, ["a", "b"])
    assert report.unmatched == 1 and report.complete and service.content() == ["A"]
    assert store.matches["b"] == {"target_id": None, "retry_at": NOW + RETRY_UNMATCHED}

    service.searched.clear()
    later = NOW + FULL_CHECK_EVERY
    await run(store, service, ["a", "b"], now=later)
    assert service.searched == []
    service.missing.clear()
    await run(store, service, ["a", "b"], now=NOW + RETRY_UNMATCHED)
    assert service.searched == ["b"] and service.content() == ["A", "B"]


async def test_a_long_playlist_is_searched_over_several_runs():
    ids = [f"t{i}" for i in range(MATCH_PER_RUN + 5)]
    store, service = Store(), Service()
    service.max_writes = 100
    first = await run(store, service, ids)
    assert first.matched == MATCH_PER_RUN and not first.complete
    second = await run(store, service, ids)
    assert second.matched == 5 and second.complete
    assert len(service.content()) == len(ids)


async def test_the_writes_per_run_are_capped():
    store, service = Store(), Service()
    service.max_writes = 2
    report = await run(store, service, ["a", "b", "c"])
    assert report.added == 2 and not report.complete
    assert (await run(store, service, ["a", "b", "c"])).complete
    assert service.content() == ["A", "B", "C"]


async def test_a_spent_quota_pauses_the_copy_until_it_starts_again():
    store, service = Store(), Service()
    service.quota_after = 1
    with pytest.raises(QuotaExceeded):
        await run(store, service, ["a", "b"])
    assert store.state["paused_until"] == NOW + timedelta(hours=12)
    assert service.content() == ["A"]  # what went through stays
    assert (await run(store, service, ["a", "b"], now=NOW + timedelta(hours=1))).skipped == "quota"

    service.quota_after = None
    await run(store, service, ["a", "b"], now=NOW + timedelta(hours=13))
    assert service.content() == ["A", "B"]


async def test_a_playlist_deleted_by_hand_is_made_again():
    store, service = Store(), Service()
    await run(store, service, ["a"])
    del service.playlists["pl1"]
    store.state.pop("synced")
    assert (await run(store, service, ["a"])).skipped == "playlist supprimée"
    assert "playlist_id" not in store.state
    report = await run(store, service, ["a"])
    assert report.created and service.content("pl2") == ["A"]


async def test_another_account_gets_its_own_playlist():
    store, service = Store(), Service()
    await run(store, service, ["a"])
    store.state.pop("synced")
    service.acct = ("other", "Autre compte")
    report = await run(store, service, ["a"])
    assert report.created and service.content("pl2") == ["A"]
    assert store.state["account_name"] == "Autre compte"


async def test_a_renamed_account_keeps_its_playlist():
    store, service = Store(), Service()
    await run(store, service, ["a"])
    store.state.pop("synced")
    service.acct = ("acc", "Nouveau nom")
    assert not (await run(store, service, ["a"])).created
    assert store.state["account_name"] == "Nouveau nom"


async def test_a_track_the_service_refuses_is_searched_again_later():
    store, service = Store(), Service(refused={"B"})
    report = await run(store, service, ["a", "b"])
    assert report.added == 1 and service.content() == ["A"]
    assert store.matches["b"] == {"target_id": None, "retry_at": NOW + RETRY_UNMATCHED}


async def test_a_removed_second_copy_is_checked_again_at_the_next_run():
    store, service = Store(), Service()
    await run(store, service, ["a"])
    store.state.pop("synced")
    service.playlists["pl1"].append(PresentItem("dup", "A"))
    report = await run(store, service, ["a"])
    assert report.removed == 1 and not report.complete
    assert (await run(store, service, ["a"])).complete


async def test_a_missing_isrc_is_filled_before_the_search():
    store, service = Store(), Service()
    filled = []

    async def fill_isrc(track):
        filled.append(track.spotify_id)
        return MirrorTrack(track.spotify_id, track.name, track.artists, isrc="FRXXX0000001")

    await run(store, service, ["a"], fill_isrc=fill_isrc)
    assert filled == ["a"]


async def test_a_track_chosen_by_hand_is_never_searched_again():
    store, service = Store(), Service(missing={"b"})
    store.matches["b"] = {"target_id": None, "retry_at": None, "manual": True}
    store.matches["c"] = {"target_id": "MINE", "retry_at": None, "manual": True}
    await run(store, service, ["a", "b", "c"])
    assert service.searched == ["a"]
    assert service.content() == ["A", "MINE"]


async def test_the_match_an_admin_replaced_leaves_the_copy():
    store, service = Store(), Service()
    await run(store, service, ["a"])
    store.state.pop("synced")
    store.matches["a"] = {"target_id": "BETTER", "manual": True, "retired": ["A"]}
    report = await run(store, service, ["a"])
    assert (report.added, report.removed) == (1, 1)
    assert service.content() == ["BETTER"]
