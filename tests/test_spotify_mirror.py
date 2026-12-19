"""The playlist's copies on each service (features/spotify/mirror.py).

Matching a Spotify track to a search result, planning a run's changes, and a
run against an in-memory store and service.
"""

from datetime import UTC, datetime, timedelta

import pytest
from spotify_fakes import CopyStore

from features.spotify.mirror import (
    MATCH_PER_RUN,
    PUT_AGAIN_AFTER,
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
    same_song,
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


def test_the_plan_adds_whats_missing_in_order():
    plan = plan_sync(["A", "B", "C"], items("B"))
    assert plan.add == ["A", "C"] and plan.remove == [] and plan.new == []


def test_the_plan_removes_a_second_copy():
    present = items("A", "A")
    plan = plan_sync(["A"], present)
    assert plan.remove == [present[1]] and plan.add == []


def test_an_unknown_entry_is_new_unless_ignored():
    present = items("A", "THEIRS", "SEEN")
    plan = plan_sync(["A"], present, ignored={"SEEN"})
    assert plan.new == [present[1]] and plan.remove == []


@pytest.mark.parametrize(
    ("left_at", "added_at", "new"),
    [
        (NOW, NOW - timedelta(days=3), False),  # the copy hasn't dropped it yet
        (NOW, NOW + timedelta(seconds=20), False),  # the bot's own entry, put while it left
        (NOW, NOW + timedelta(hours=1), True),  # someone added it again
        (NOW, None, False),  # the service doesn't say when
        (None, NOW, False),  # it left before the bot kept the dates
    ],
)
def test_a_song_that_left_comes_back_only_when_added_again(left_at, added_at, new):
    entry = PresentItem("i", "OLD", added_at)
    plan = plan_sync(["A"], [entry], left={"OLD": left_at})
    assert (plan.new, plan.remove) == (([entry], []) if new else ([], [entry]))


def test_a_second_version_left_alone_stays_so():
    entry = PresentItem("i", "OLD", NOW + timedelta(hours=1))
    plan = plan_sync([], [entry], left={"OLD": NOW}, ignored={"OLD"})
    assert plan.new == [] and plan.remove == []


# --- The same song ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "other", "same"),
    [
        ("Formidable", "Formidable (Clip Officiel)", True),
        ("Formidable - 2013 Remaster", "Formidable", True),
        ("Formidable", "Formidable (Kungs Remix)", False),
        ("Formidable (Kungs Remix)", "Formidable", False),
        ("Formidable (Kungs Remix)", "Formidable (Other Remix)", False),
        ("Formidable - Kungs Remix", "Formidable (Kungs Remix)", True),
        ("Formidable", "Papaoutai", False),
    ],
)
def test_a_remix_is_only_itself(name, other, same):
    track = MirrorTrack("a", name, ("Stromae",), 213)
    assert same_song(track, MirrorTrack("?", other, ("Stromae",), 214)) is same


def test_one_isrc_is_one_recording():
    track = MirrorTrack("a", "Formidable", ("Stromae",), isrc="FRUM70902424")
    assert same_song(track, MirrorTrack("?", "x", ("y",), isrc="FRUM70902424"))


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


CHECK_EVERY = timedelta(hours=6)


class Service:
    """A service whose catalogue has a track per Spotify id, upper-cased."""

    service = "fake"
    max_writes = 10
    check_every = CHECK_EVERY

    def __init__(self, *, missing=(), refused=(), account=("acc", "Compte")) -> None:
        self.playlists: dict[str, list[PresentItem]] = {}
        self.missing = set(missing)
        self.refused = set(refused)
        self.searched: list[str] = []
        self.acct = account
        self.quota_after: int | None = None
        self.writes = 0
        self.made = 0

    async def version(self, playlist_id):
        return None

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
    store, service = CopyStore(), Service()
    report = await run(store, service, ["a", "b"])
    assert report.created and report.added == 2 and report.complete
    assert service.content() == ["A", "B"]
    assert service.created == ("Playlist du serveur", "Copie")
    assert store.state["account_id"] == "acc" and store.state["playlist_id"] == "pl1"


async def test_a_new_playlist_the_service_cant_read_yet_is_kept():
    class SlowService(Service):
        async def list_items(self, playlist_id):
            raise PlaylistGone(playlist_id)  # YouTube, just after the creation

    store, service = CopyStore(), SlowService()
    report = await run(store, service, ["a", "b"])
    assert report.created and report.added == 2
    assert store.state["playlist_id"] == "pl1" and service.content() == ["A", "B"]


async def test_an_unchanged_playlist_costs_no_call_until_the_next_check():
    store, service = CopyStore(), Service()
    await run(store, service, ["a"])
    service.searched.clear()
    assert (await run(store, service, ["a"], now=NOW + timedelta(hours=1))).skipped == "à jour"
    # The next check puts back what someone deleted there.
    service.playlists["pl1"].clear()
    report = await run(store, service, ["a"], now=NOW + CHECK_EVERY)
    assert report.added == 1 and report.put_back == ["a"] and service.content() == ["A"]
    assert service.searched == []  # known: not searched again


async def test_the_playlists_changes_are_followed_and_a_foreign_entry_reported():
    store, service = CopyStore(), Service()
    await run(store, service, ["a", "b"])
    service.playlists["pl1"].append(PresentItem("theirs", "THEIRS"))
    store.removed["a"] = NOW
    report = await run(store, service, ["b", "c"])
    assert (report.added, report.removed, report.put_back) == (1, 1, [])
    assert [i.target_id for i in report.new] == ["THEIRS"]
    assert service.content() == ["B", "THEIRS", "C"]
    # Not up to date until the extension took it in: it is reported again.
    assert not report.complete
    assert [i.target_id for i in (await run(store, service, ["b", "c"])).new] == ["THEIRS"]


async def test_a_song_removed_before_the_dates_were_kept_can_be_added_again():
    store, service = CopyStore(), Service()
    await run(store, service, ["a", "b"])
    report = await run(store, service, ["a"])
    assert report.removed == 1 and service.content() == ["A"]
    assert store.removed == {"b": NOW}
    later = NOW + timedelta(days=2)
    service.playlists["pl1"].append(PresentItem("again", "B", later))
    report = await run(store, service, ["a"], now=later + CHECK_EVERY)
    assert [i.target_id for i in report.new] == ["B"] and service.content() == ["A", "B"]


async def test_an_empty_playlist_never_empties_a_copy():
    """A new server, or a lost database: only what is known to have left goes."""
    store, service = CopyStore(), Service()
    await run(store, service, ["a", "b", "c"])
    store.removed["c"] = NOW
    report = await run(store, service, [])
    assert report.removed == 1 and service.content() == ["A", "B"]


async def test_half_a_playlist_is_read_twice_before_it_is_believed():
    ids = [f"t{i}" for i in range(20)]
    store, service = CopyStore(), Service()
    service.max_writes = 100
    await run(store, service, ids)
    whole = list(service.playlists["pl1"])
    service.playlists["pl1"] = []
    first = await run(store, service, ids, now=NOW + CHECK_EVERY)
    assert "20 titres disparus" in first.skipped and first.added == 0
    # The service was wrong: nothing was put there twice.
    service.playlists["pl1"] = whole
    assert (await run(store, service, ids, now=NOW + CHECK_EVERY)).added == 0
    # Emptied for good: put back at the second reading.
    service.playlists["pl1"] = []
    later = NOW + 2 * CHECK_EVERY
    await run(store, service, ids, now=later)
    report = await run(store, service, ids, now=later)
    assert report.added == 20 and len(report.put_back) == 20


async def test_a_song_the_service_never_shows_isnt_put_there_at_each_run():
    class Blind(Service):
        async def list_items(self, playlist_id):
            return []

    store, service = CopyStore(), Blind()
    at = NOW
    await run(store, service, ["a"], now=at)
    puts = []
    for _ in range(40):
        at += timedelta(hours=1)
        store.state.pop("synced", None)
        puts.append((await run(store, service, ["a"], now=at)).added)
    assert timedelta(hours=1) == PUT_AGAIN_AFTER
    assert [i for i, n in enumerate(puts) if n] == [0, 4, 20]  # after 1 h, 4 h, 16 h


async def test_a_song_that_leaves_while_it_is_put_isnt_taken_for_a_new_one():
    store, service = CopyStore(), Service()
    store.matches["a"] = {"target_id": "A"}

    class Leaving(Service):
        async def add(self, playlist_id, target_ids):
            store.removed["a"] = NOW - timedelta(minutes=10)  # /musique retirer, meanwhile
            entries = self.playlists[playlist_id]
            entries += [PresentItem(t, t, NOW + timedelta(seconds=1)) for t in target_ids]
            return []

    service = Leaving()
    await run(store, service, ["a", "b"])
    report = await run(store, service, ["b"])
    assert report.new == [] and report.removed == 1 and service.content() == ["B"]


class Fixed(Service):
    """A playlist the bot didn't make, with a version (Spotify's)."""

    service = "spotify"
    check_every = timedelta(days=1)

    def __init__(self, *present, **kwargs):
        super().__init__(**kwargs)
        self.playlists["fixed"] = [PresentItem(t, t, NOW - timedelta(days=9)) for t in present]
        self.reads = 0

    async def account(self):
        raise AssertionError("the playlist is a setting")

    async def version(self, playlist_id):
        return str(self.content("fixed"))

    async def list_items(self, playlist_id):
        self.reads += 1
        return await super().list_items(playlist_id)


async def fixed_run(store, service, ids, **kwargs):
    return await run(store, service, ids, playlist_id="fixed", **kwargs)


async def test_a_songs_own_id_needs_no_search_and_the_version_says_when_to_read():
    store, service = CopyStore(), Fixed("a")
    report = await fixed_run(store, service, ["a", "b"])
    assert service.searched == [] and report.added == 1 and not report.created
    await fixed_run(store, service, ["a", "b"])  # its own change moved the version
    assert service.reads == 2
    assert (await fixed_run(store, service, ["a", "b"])).skipped == "à jour" and service.reads == 2
    service.playlists["fixed"].pop(0)
    report = await fixed_run(store, service, ["a", "b"])
    assert report.put_back == ["a"] and service.content("fixed") == ["b", "a"]


async def test_a_song_from_elsewhere_is_searched_there():
    store, service = CopyStore(), Fixed(missing={"dz-1"})
    await fixed_run(store, service, ["yt-x", "dz-1"])
    assert service.searched == ["yt-x", "dz-1"] and service.content("fixed") == ["YT-X"]


async def test_another_spotify_playlist_gets_every_song_and_gives_its_own():
    store, service = CopyStore({"playlist_id": "old", "synced": "x", "placed": ["a"]}), Fixed("z")
    report = await fixed_run(store, service, ["a"])
    assert [i.target_id for i in report.new] == ["z"] and report.put_back == []
    assert store.state["playlist_id"] == "fixed" and service.content("fixed") == ["z", "a"]


async def test_a_track_not_found_is_searched_again_a_week_later():
    store, service = CopyStore(), Service(missing={"b"})
    report = await run(store, service, ["a", "b"])
    assert report.unmatched == 1 and report.complete and service.content() == ["A"]
    assert store.matches["b"] == {"target_id": None, "retry_at": NOW + RETRY_UNMATCHED}

    service.searched.clear()
    later = NOW + timedelta(days=1)
    await run(store, service, ["a", "b"], now=later)
    assert service.searched == []
    service.missing.clear()
    await run(store, service, ["a", "b"], now=NOW + RETRY_UNMATCHED)
    assert service.searched == ["b"] and service.content() == ["A", "B"]


async def test_a_long_playlist_is_searched_over_several_runs():
    ids = [f"t{i}" for i in range(MATCH_PER_RUN + 5)]
    store, service = CopyStore(), Service()
    service.max_writes = 100
    first = await run(store, service, ids)
    assert first.matched == MATCH_PER_RUN and not first.complete
    second = await run(store, service, ids)
    assert second.matched == 5 and second.complete
    assert len(service.content()) == len(ids)


async def test_the_writes_per_run_are_capped():
    store, service = CopyStore(), Service()
    service.max_writes = 2
    report = await run(store, service, ["a", "b", "c"])
    assert report.added == 2 and not report.complete
    assert (await run(store, service, ["a", "b", "c"])).complete
    assert service.content() == ["A", "B", "C"]


async def test_a_spent_quota_pauses_the_copy_until_it_starts_again():
    store, service = CopyStore(), Service()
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
    store, service = CopyStore(), Service()
    await run(store, service, ["a"])
    del service.playlists["pl1"]
    store.state.pop("synced")
    assert (await run(store, service, ["a"])).skipped == "playlist supprimée"
    assert "playlist_id" not in store.state
    report = await run(store, service, ["a"])
    assert report.created and service.content("pl2") == ["A"]


async def test_another_account_gets_its_own_playlist():
    store, service = CopyStore(), Service()
    await run(store, service, ["a"])
    store.state.pop("synced")
    service.acct = ("other", "Autre compte")
    report = await run(store, service, ["a"])
    assert report.created and service.content("pl2") == ["A"]
    assert store.state["account_name"] == "Autre compte"


async def test_a_renamed_account_keeps_its_playlist():
    store, service = CopyStore(), Service()
    await run(store, service, ["a"])
    store.state.pop("synced")
    service.acct = ("acc", "Nouveau nom")
    assert not (await run(store, service, ["a"])).created
    assert store.state["account_name"] == "Nouveau nom"


async def test_a_track_the_service_refuses_is_searched_again_later():
    store, service = CopyStore(), Service(refused={"B"})
    report = await run(store, service, ["a", "b"])
    assert report.added == 1 and service.content() == ["A"]
    assert store.matches["b"] == {"target_id": None, "retry_at": NOW + RETRY_UNMATCHED}


async def test_a_removed_second_copy_is_checked_again_at_the_next_run():
    store, service = CopyStore(), Service()
    await run(store, service, ["a"])
    store.state.pop("synced")
    service.playlists["pl1"].append(PresentItem("dup", "A"))
    report = await run(store, service, ["a"])
    assert report.removed == 1 and not report.complete
    assert (await run(store, service, ["a"])).complete


async def test_a_missing_isrc_is_filled_before_the_search():
    store, service = CopyStore(), Service()
    filled = []

    async def fill_isrc(track):
        filled.append(track.spotify_id)
        return MirrorTrack(track.spotify_id, track.name, track.artists, isrc="FRXXX0000001")

    await run(store, service, ["a"], fill_isrc=fill_isrc)
    assert filled == ["a"]


async def test_a_track_chosen_by_hand_is_never_searched_again():
    store, service = CopyStore(), Service(missing={"b"})
    store.matches["b"] = {"target_id": None, "retry_at": None, "manual": True}
    store.matches["c"] = {"target_id": "MINE", "retry_at": None, "manual": True}
    await run(store, service, ["a", "b", "c"])
    assert service.searched == ["a"]
    assert service.content() == ["A", "MINE"]


async def test_the_match_an_admin_replaced_leaves_the_copy():
    store, service = CopyStore(), Service()
    await run(store, service, ["a"])
    store.state.pop("synced")
    store.matches["a"] = {"target_id": "BETTER", "manual": True, "retired": ["A"]}
    report = await run(store, service, ["a"])
    assert (report.added, report.removed) == (1, 1)
    assert service.content() == ["BETTER"]


async def test_an_error_shown_on_the_dashboard_is_cleared_by_the_next_run():
    store, service = CopyStore(), Service()
    await run(store, service, ["a"])
    store.state["last_error"] = {"message": "down"}
    assert (await run(store, service, ["a"])).complete
    del store.state["last_error"]  # what ``mark_mirror_synced`` does
    assert (await run(store, service, ["a"])).skipped == "à jour"
