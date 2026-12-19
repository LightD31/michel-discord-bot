"""YouTube and Deezer as targets of the playlist copy (features/spotify/mirror_targets.py)."""

from datetime import UTC, datetime, timedelta

import pytest
import spotipy

from features.spotify import mirror_targets
from features.spotify.mirror import MirrorTrack, PlaylistGone, PresentItem, QuotaExceeded
from features.spotify.mirror_targets import (
    DeezerTarget,
    SpotifyTarget,
    YoutubeTarget,
    deezer_candidate,
    playlist_link,
    search_query,
    search_title,
    video_title,
    youtube_candidate,
)
from src.integrations import deezer
from src.integrations.youtube_playlists import YoutubeError

NOW = datetime(2026, 12, 17, 20, 0, tzinfo=UTC)
TRACK = MirrorTrack("sp1", "Formidable (Live) - Remastered", ("Stromae", "X"), 213, None)


def test_the_search_drops_the_version_and_keeps_the_first_artist():
    assert search_title("Tout va bien (feat. Naps & Ninho)") == "Tout va bien"
    assert search_title("Bohemian Rhapsody - Remastered 2011") == "Bohemian Rhapsody"
    assert search_title("(Untitled)") == "(Untitled)"
    assert search_query(TRACK) == "Stromae Formidable"
    assert search_query(MirrorTrack("x", "Song", ())) == "Song"


def test_the_copies_have_a_page_each():
    assert playlist_link("youtube", "PL1") == "https://music.youtube.com/playlist?list=PL1"
    assert playlist_link("deezer", "42") == "https://www.deezer.com/playlist/42"


def test_youtube_results_become_candidates():
    song = youtube_candidate(
        {
            "resultType": "song",
            "videoId": "v",
            "title": "T",
            "artists": [{"name": "A"}, "junk"],
            "duration_seconds": 200,
        }
    )
    assert song.official and not song.video and song.artists == ("A",)
    clip = youtube_candidate({"videoId": "c", "videoType": "MUSIC_VIDEO_TYPE_OMV"})
    assert clip.official and clip.video and clip.duration_s is None
    upload = youtube_candidate({"videoId": "u", "videoType": "MUSIC_VIDEO_TYPE_UGC"})
    assert not upload.official and upload.video


def test_deezer_rows_become_candidates():
    row = {
        "id": 1,
        "title": "T",
        "duration": 210,
        "artist": {"name": "A"},
        "contributors": [{"name": "B"}, {}],
    }
    candidate = deezer_candidate(row)
    assert candidate.target_id == "1" and candidate.artists == ("A", "B") and candidate.official


# --- YouTube ------------------------------------------------------------------------


VIDEOS = [
    {
        "id": "topic",
        "snippet": {
            "title": "Formidable",
            "channelTitle": "Stromae - Topic",
            "thumbnails": {"high": {"url": "https://i/hq.jpg"}},
        },
        "contentDetails": {"duration": "PT3M33S"},
    },
    {
        "id": "clip",
        "snippet": {"title": "Stromae - Formidable (Clip Officiel)", "channelTitle": "StromaeVEVO"},
        "contentDetails": {"duration": "PT1H2S"},
    },
    {"id": "hidden", "snippet": {"title": "x"}, "status": {"privacyStatus": "private"}},
]


class Account:
    def __init__(self, error: YoutubeError | None = None, on: str = ""):
        self.error, self.on = error, on
        self.inserted: list[str] = []
        self.deleted: list[str] = []

    def _maybe_fail(self, name):
        if self.error is not None and self.on == name:
            raise self.error

    async def channel(self):
        self._maybe_fail("channel")
        return "UC1", "Chaîne"

    async def create_playlist(self, title, description, privacy):
        self._maybe_fail("create")
        self.privacy = privacy
        return "PL1"

    async def playlist_items(self, playlist_id):
        self._maybe_fail("items")
        return [("it1", "v1", NOW.isoformat())]

    async def videos(self, video_ids):
        self._maybe_fail("videos")
        return [v for v in VIDEOS if v["id"] in video_ids]

    async def insert_item(self, playlist_id, video_id):
        if video_id == "gone":
            raise YoutubeError("x", status=404, reason="videoNotFound")
        self._maybe_fail("insert")
        self.inserted.append(video_id)

    async def delete_item(self, item_id):
        if item_id == "already-gone":
            raise YoutubeError("x", status=404, reason="playlistItemNotFound")
        self._maybe_fail("delete")
        self.deleted.append(item_id)


def youtube(account):
    return YoutubeTarget(account, "unlisted", lambda: NOW)


async def test_youtube_calls_go_through():
    account = Account()
    target = youtube(account)
    assert await target.account() == ("UC1", "Chaîne")
    assert await target.create_playlist("T", "D") == "PL1" and account.privacy == "unlisted"
    assert await target.list_items("PL1") == [PresentItem("it1", "v1", NOW)]
    assert await target.add("PL1", ["v2", "gone", "v3"]) == ["gone"]
    assert account.inserted == ["v2", "v3"]
    await target.remove("PL1", [PresentItem("already-gone", "v"), PresentItem("it1", "v1")])
    assert account.deleted == ["it1"]


@pytest.mark.parametrize(
    ("reason", "until"),
    [
        ("quotaExceeded", datetime(2026, 12, 18, 8, 0, tzinfo=UTC)),
        ("rateLimitExceeded", NOW + timedelta(hours=1)),
    ],
)
@pytest.mark.parametrize("call", ["insert", "delete", "create", "channel"])
async def test_a_spent_quota_pauses_until_it_comes_back(reason, until, call):
    target = youtube(Account(YoutubeError("x", status=403, reason=reason), on=call))
    with pytest.raises(QuotaExceeded) as paused:
        if call == "insert":
            await target.add("PL1", ["v"])
        elif call == "delete":
            await target.remove("PL1", [PresentItem("it", "v")])
        elif call == "create":
            await target.create_playlist("T", "D")
        else:
            await target.account()
    assert paused.value.until == until


async def test_a_deleted_youtube_playlist_is_gone():
    gone = YoutubeError("x", status=404, reason="playlistNotFound")
    with pytest.raises(PlaylistGone):
        await youtube(Account(gone, on="items")).list_items("PL1")
    with pytest.raises(PlaylistGone):
        await youtube(Account(gone, on="insert")).add("PL1", ["v"])


async def test_other_youtube_errors_pass_through():
    error = YoutubeError("x", status=500)
    with pytest.raises(YoutubeError):
        await youtube(Account(error, on="items")).list_items("PL1")
    with pytest.raises(YoutubeError):
        await youtube(Account(error, on="insert")).add("PL1", ["v"])


async def test_youtube_searches_songs_then_videos(monkeypatch):
    searched = []
    results = {
        "songs": [],
        "videos": [
            {"videoId": "fan", "title": "Formidable (Lyrics)", "artists": [{"name": "Fan"}]},
            {
                "videoId": "clip",
                "title": "Formidable",
                "artists": [{"name": "Stromae"}],
                "videoType": "MUSIC_VIDEO_TYPE_OMV",
                "duration_seconds": 294,
            },
        ],
    }

    async def search_music(query, search_filter):
        searched.append((query, search_filter))
        return results[search_filter]

    monkeypatch.setattr(mirror_targets, "search_music", search_music)
    track = MirrorTrack("sp", "Formidable", ("Stromae",), 213)
    assert await youtube(Account()).find(track) == "clip"
    assert searched == [("Stromae Formidable", "songs"), ("Stromae Formidable", "videos")]
    results["videos"] = []
    assert await youtube(Account()).find(track) is None


# --- Deezer --------------------------------------------------------------------------


class Session:
    user_id, user_name = "42", "Michel"

    def __init__(self, gone=False):
        self.gone = gone
        self.added: list[list[str]] = []
        self.deleted: list[list[str]] = []

    async def create_playlist(self, title, description, *, public):
        self.public = public
        return "777"

    async def playlist_songs(self, playlist_id):
        if self.gone:
            raise deezer.DeezerPlaylistGone("x")
        return [("1", 1797000000), ("1", 0), ("2", 0)]

    async def add_songs(self, playlist_id, ids):
        if self.gone:
            raise deezer.DeezerPlaylistGone("x")
        self.added.append(ids)

    async def delete_songs(self, playlist_id, ids):
        self.deleted.append(ids)


async def test_deezer_calls_go_through():
    session = Session()
    target = DeezerTarget(session, "https://api", public=False)
    assert await target.account() == ("42", "Michel")
    assert await target.create_playlist("T", "D") == "777" and session.public is False
    assert [i.target_id for i in await target.list_items("777")] == ["1", "1", "2"]
    assert await target.add("777", ["3", "4"]) == [] and session.added == [["3", "4"]]
    await target.remove("777", [PresentItem("1", "1"), PresentItem("1", "1")])
    assert session.deleted == [["1"]]  # once: Deezer removes every copy


async def test_a_deleted_deezer_playlist_is_gone():
    target = DeezerTarget(Session(gone=True), "https://api", public=True)
    with pytest.raises(PlaylistGone):
        await target.list_items("777")
    with pytest.raises(PlaylistGone):
        await target.add("777", ["1"])


async def test_deezer_finds_a_track_by_isrc_then_by_search(monkeypatch):
    async def track_by_isrc(api, isrc):
        return {"id": 99} if isrc == "FRUM70902424" else None

    async def search_tracks(api, artist, title):
        assert (artist, title) == ("Stromae", "Formidable")
        return [{"id": 5, "title": "Formidable", "artist": {"name": "Stromae"}, "duration": 215}]

    monkeypatch.setattr(deezer, "track_by_isrc", track_by_isrc)
    monkeypatch.setattr(deezer, "search_tracks", search_tracks)
    target = DeezerTarget(Session(), "https://api", public=True)
    with_isrc = MirrorTrack("sp", "Formidable", ("Stromae",), 213, "FRUM70902424")
    assert await target.find(with_isrc) == "99"
    assert await target.find(MirrorTrack("sp", "Formidable", ("Stromae",), 213, "XX")) == "5"


def test_the_candidates_are_ranked_as_the_bot_would_pick():
    track = MirrorTrack("sp", "Formidable", ("Stromae",), 213)
    upload = mirror_targets.Candidate(
        "u", "Stromae - Formidable (Lyrics)", ("Fan",), 214, video=True
    )
    other = mirror_targets.Candidate("o", "Papaoutai", ("Stromae",), 232)
    song = mirror_targets.Candidate("s", "Formidable", ("Stromae",), 213, official=True)
    ranking = mirror_targets.ranked(track, [upload, other, song, song])
    assert [(c.target_id, points is not None) for c, points in ranking] == [
        ("s", True),
        ("u", True),
        ("o", False),
    ]


def test_a_candidate_has_a_page_to_listen_to():
    assert mirror_targets.track_link("youtube", "abc") == "https://music.youtube.com/watch?v=abc"
    assert mirror_targets.track_link("deezer", "42") == "https://www.deezer.com/track/42"


async def test_the_candidates_of_each_service(monkeypatch):
    async def search_music(query, search_filter):
        return [{"videoId": f"{search_filter}-1", "title": query}]

    async def track_by_isrc(api, isrc):
        return {"id": 9, "title": "By ISRC"}

    async def search_tracks(api, artist, title):
        assert artist == ""
        return [{"id": 10, "title": title}]

    monkeypatch.setattr(mirror_targets, "search_music", search_music)
    monkeypatch.setattr(deezer, "track_by_isrc", track_by_isrc)
    monkeypatch.setattr(deezer, "search_tracks", search_tracks)
    youtube_found = await mirror_targets.youtube_candidates("q")
    assert [c.target_id for c in youtube_found] == ["songs-1", "videos-1"]
    deezer_found = await mirror_targets.deezer_candidates("https://api", "q", "FRUM70902424")
    assert [c.target_id for c in deezer_found] == ["9", "10"]
    assert [c.target_id for c in await mirror_targets.deezer_candidates("https://api", "q")] == [
        "10"
    ]


# --- What someone added there ---------------------------------------------------------


async def test_a_video_is_described_by_its_title_or_its_channel():
    found = await youtube(Account()).describe(["topic", "clip", "hidden", "deleted"])
    assert set(found) == {"topic", "clip"}
    topic, clip = found["topic"], found["clip"]
    assert topic.track == MirrorTrack("topic", "Formidable", ("Stromae",), 213)
    assert topic.image == "https://i/hq.jpg" and not topic.video
    assert clip.track == MirrorTrack("clip", "Formidable", ("Stromae",), 3602) and clip.video


@pytest.mark.parametrize(
    ("title", "channel", "expected"),
    [
        ("A - B (Kungs Remix)", "Label", ("A", "B (Kungs Remix)")),
        ("B [Official Audio]", "A Official", ("A", "B")),
        ("(Official Video)", "A", ("A", "(Official Video)")),
    ],
)
def test_the_artist_and_song_of_a_video(title, channel, expected):
    assert video_title(title, channel) == expected


async def test_a_deezer_track_is_described_by_the_catalogue(monkeypatch):
    async def track(api, track_id):
        if track_id == "-5":
            return None
        return {
            "id": 1,
            "title": "Formidable",
            "artist": {"name": "Stromae"},
            "contributors": [{"name": "Stromae"}],
            "duration": 213,
            "isrc": "frum70902424",
            "album": {"title": "Racine carrée", "cover_big": "https://c"},
        }

    monkeypatch.setattr(deezer, "track", track)
    found = await DeezerTarget(Session(), "https://api", public=True).describe(["1", "-5"])
    assert list(found) == ["1"]
    assert found["1"].track == MirrorTrack("1", "Formidable", ("Stromae",), 213, "FRUM70902424")
    assert (found["1"].album, found["1"].image) == ("Racine carrée", "https://c")


# --- Spotify --------------------------------------------------------------------------


def row(track_id, added_at="2026-12-01T10:00:00Z", **track):
    return {"added_at": added_at, "track": {"id": track_id, "name": track_id, **track}}


class SpotifyApi:
    def __init__(self, *rows, unknown=(), found=()):
        self.rows, self.unknown, self.found = list(rows), set(unknown), list(found)
        self.calls: list[tuple] = []

    async def playlist(self, playlist_id, fields):
        return {"snapshot_id": "s1"}

    async def playlist_tracks(self, playlist_id, limit, offset):
        return {"items": self.rows[:2], "next": len(self.rows) > 2}

    async def next(self, page):
        return {"items": self.rows[2:], "next": None}

    async def playlist_add_items(self, playlist_id, ids, position=None):
        if self.unknown & set(ids):
            raise spotipy.SpotifyException(400, -1, "invalid")
        self.calls.append(("add", list(ids), position))

    async def playlist_remove_all_occurrences_of_items(self, playlist_id, ids):
        self.calls.append(("remove", list(ids)))

    async def search(self, query, limit, type, market):  # noqa: A002
        self.calls.append(("search", query))
        return {"tracks": {"items": self.found}}


async def test_spotify_lists_tracks_once_and_leaves_out_what_isnt_one():
    api = SpotifyApi(
        row("a"), row("b"), row("a"), row(None), row("ep", type="episode"), {"track": None}
    )
    target = SpotifyTarget(api)
    assert await target.version("p") == "s1"
    listed = await target.list_items("p")
    assert [i.target_id for i in listed] == ["a", "b"]
    assert listed[0].added_at == datetime(2026, 12, 1, 10, tzinfo=UTC)
    assert listed[0].data["track"]["name"] == "a"
    assert api.calls == [("remove", ["a"]), ("add", ["a"], 0)]


async def test_one_track_spotify_doesnt_know_refuses_only_itself():
    api = SpotifyApi(unknown={"bad"})
    assert await SpotifyTarget(api).add("p", ["a", "bad", "b"]) == ["bad"]
    assert [c[1] for c in api.calls] == [["a"], ["b"]]
    await SpotifyTarget(api).remove("p", [PresentItem("a", "a"), PresentItem("a", "a")])
    assert api.calls[-1] == ("remove", ["a"])


async def test_spotify_doesnt_answer_a_remix_with_the_original():
    original = {"id": "o", "name": "Formidable", "artists": [{"name": "Stromae"}]}
    remix = {"id": "r", "name": "Formidable - Kungs Remix", "artists": [{"name": "Stromae"}]}
    wanted = MirrorTrack("yt-x", "Formidable (Kungs Remix)", ("Stromae",), isrc="FRUM70902424")
    api = SpotifyApi(found=[original])
    assert await SpotifyTarget(api).find(wanted) is None
    assert api.calls[0] == ("search", "isrc:FRUM70902424")
    assert await SpotifyTarget(SpotifyApi(found=[original, remix])).find(wanted) == "r"
