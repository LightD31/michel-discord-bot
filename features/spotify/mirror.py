"""The server's playlist, kept the same on every service. No Discord.

The playlist is the bot's own (``playlistItemsFull``, ``songs.py``). Spotify,
YouTube and Deezer each hold a copy, and each run of :func:`sync_mirror` brings
one in line:

- a song missing from the copy is put there, also when someone deleted it in the
  service's app: a song leaves by the daily vote or ``/musique retirer`` only;
- a song that left the playlist is removed from the copy;
- an entry the bot doesn't know was added by someone there. The run reports it
  (``MirrorReport.new``) and the extension adds it to the playlist.

What tells a song someone added again from one the copy hasn't dropped yet is
*when*: the bot keeps the date each song left the playlist
(``playlist_removed``), and a service says when an entry was added.

What the bot knows about a copy lives in two collections (``SpotifyRepository``):
``mirror_state`` (one document per service: its playlist, the songs in place at
the last complete run, a quota pause) and ``mirror_tracks`` (one per service and
song: the service's id for it, or none found yet and when to search again;
``spotify_id`` there is the song's id, whatever service it names). The copy is
read at each run that has something to do, so a run cut short (a crash, a
quota) is finished by the next one without adding a track twice.

An admin can choose a song's match by hand from the dashboard
(``routes/spotify_mirror.py``): it is never searched again, and the one it
replaces (``retired``) is removed from the copy.
"""

from __future__ import annotations

import hashlib
import re
import time
import unicodedata
from collections.abc import Awaitable, Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Protocol
from zoneinfo import ZoneInfo

from features.spotify.songs import native_target, targets_on

# Songs searched per service and run: the searches are polite, and a
# first copy of a long playlist spreads over a few runs.
MATCH_PER_RUN = 25
# A track the service doesn't have is searched for again after this long.
RETRY_UNMATCHED = timedelta(days=7)
# A date of the service's this close to a song's removal is the bot's own entry,
# not someone adding the song again (the clocks differ a little).
READDED_AFTER = timedelta(minutes=1)
# A song put on the copy that the next reading doesn't show isn't put there again
# at once: an hour later, then four, sixteen…, up to a week.
PUT_AGAIN_AFTER = timedelta(hours=1)
PUT_AGAIN_AT_MOST = timedelta(days=7)
# A copy that lost more songs than this since the last run (and more than a
# fifth) is read a second time before they are put back: a service may answer
# with half a playlist.
MAX_SUDDEN_LOSS = 10
# How far a candidate's length may be from the song's, in seconds: an artist's
# music video often has an intro or a scene that the track doesn't, where an
# upload of the track by someone else has no reason to be longer.
MAX_DURATION_GAP = 15
MAX_UPLOAD_DURATION_GAP = 20
MAX_OFFICIAL_VIDEO_DURATION_GAP = 150

# YouTube's daily quota starts again at midnight, Pacific time.
_PACIFIC = ZoneInfo("America/Los_Angeles")


class PlaylistGone(Exception):
    """The playlist the bot made on the service no longer exists (deleted by hand)."""


class QuotaExceeded(Exception):
    """The service refuses more changes until *until*."""

    def __init__(self, until: datetime) -> None:
        super().__init__(f"quota épuisé jusqu'à {until.isoformat()}")
        self.until = until


@dataclass(frozen=True)
class MirrorTrack:
    """A song of the playlist, as the copies need it (``spotify_id``: its ``_id``)."""

    spotify_id: str
    name: str
    artists: tuple[str, ...]
    duration_s: int | None = None
    isrc: str | None = None

    @classmethod
    def from_playlist_item(cls, doc: dict[str, Any]) -> MirrorTrack:
        """From a ``playlistItemsFull`` document."""
        duration = doc.get("duration_ms")
        return cls(
            spotify_id=str(doc["_id"]),
            name=str(doc.get("name") or ""),
            artists=tuple(str(a) for a in doc.get("artists") or () if a),
            duration_s=round(duration / 1000) if isinstance(duration, int | float) else None,
            isrc=str(doc["isrc"]).upper() if doc.get("isrc") else None,
        )


@dataclass(frozen=True)
class Candidate:
    """A search result on the service.

    *official* is a track of the service's catalogue (a YouTube Music "song",
    an artist's own music video, any Deezer track), not a member's upload.
    """

    target_id: str
    title: str
    artists: tuple[str, ...] = ()
    duration_s: int | None = None
    official: bool = False
    video: bool = False


@dataclass(frozen=True)
class PresentItem:
    """An entry of the service's playlist: its own id, and the track it holds.

    *added_at* is when it was put there, when the service says so; *data* what
    the service answered about it, when that describes the track.
    """

    item_id: str
    target_id: str
    added_at: datetime | None = None
    data: dict[str, Any] | None = field(default=None, compare=False)


@dataclass
class SyncPlan:
    """What a run changes on the service."""

    add: list[str] = field(default_factory=list)
    remove: list[PresentItem] = field(default_factory=list)
    # Entries nobody told the bot about: someone added them on the service.
    new: list[PresentItem] = field(default_factory=list)


@dataclass
class MirrorReport:
    """How a run went, for the logs."""

    service: str
    skipped: str = ""
    created: bool = False
    matched: int = 0
    unmatched: int = 0
    added: int = 0
    removed: int = 0
    complete: bool = False
    # Entries to add to the playlist (the extension does, and announces them).
    new: list[PresentItem] = field(default_factory=list)
    # Songs put back after someone deleted them on the service.
    put_back: list[str] = field(default_factory=list)
    # What the copy held, when it was read.
    present: list[PresentItem] = field(default_factory=list)


class MirrorTarget(Protocol):
    """One service the playlist is copied to (``features/spotify/mirror_targets.py``)."""

    service: str
    # Changes (an add or a removal) per run: YouTube charges each against a daily quota.
    max_writes: int
    # How long an up-to-date copy whose version didn't change goes unread.
    check_every: timedelta

    async def version(self, playlist_id: str) -> str | None:
        """What changes with the playlist's content, ``None`` when the service has no such thing."""
        ...

    async def account(self) -> tuple[str, str]:
        """The connected account: ``(id, name)``."""
        ...

    async def create_playlist(self, title: str, description: str) -> str: ...

    async def list_items(self, playlist_id: str) -> list[PresentItem]:
        """The playlist's entries, in order; raises :class:`PlaylistGone`."""
        ...

    async def find(self, track: MirrorTrack) -> str | None:
        """The service's id for *track*, or ``None`` when it has no good match."""
        ...

    async def add(self, playlist_id: str, target_ids: Sequence[str]) -> list[str]:
        """Append *target_ids*; returns those the service refused (gone since matched)."""
        ...

    async def remove(self, playlist_id: str, items: Sequence[PresentItem]) -> None: ...


class MirrorStore(Protocol):
    """The part of ``SpotifyRepository`` a run uses (its methods return awaitables)."""

    def mirror_state(self, service: str) -> Awaitable[dict[str, Any] | None]: ...
    def set_mirror_playlist(
        self, service: str, account_id: str, account_name: str, playlist_id: str
    ) -> Awaitable[None]: ...
    def set_mirror_account_name(self, service: str, account_name: str) -> Awaitable[None]: ...
    def forget_mirror_playlist(self, service: str, playlist_id: str) -> Awaitable[None]: ...
    def pause_mirror(self, service: str, until: datetime) -> Awaitable[None]: ...
    def mark_mirror_synced(
        self, service: str, digest: str, at: datetime, *, version: str | None, placed: list[str]
    ) -> Awaitable[None]: ...
    def suspect_mirror_loss(self, service: str, placed: int) -> Awaitable[None]: ...
    def record_mirror_puts(
        self, service: str, put: Mapping[str, int], seen: Collection[str], at: datetime
    ) -> Awaitable[None]: ...
    def removed_songs(self) -> Awaitable[dict[str, datetime]]: ...
    def record_past_removals(self, song_ids: Collection[str], at: datetime) -> Awaitable[None]: ...
    def postpone_removals(self, song_ids: Collection[str], at: datetime) -> Awaitable[None]: ...
    def mirror_matches(self, service: str) -> Awaitable[dict[str, dict[str, Any]]]: ...
    def save_mirror_match(
        self, service: str, track: MirrorTrack, target_id: str | None, retry_at: datetime | None
    ) -> Awaitable[None]: ...


# --- Matching ---------------------------------------------------------------

# A version the Spotify track must name too, or the candidate is another recording.
_OTHER_VERSIONS = (
    "live",
    "karaoke",
    "cover",
    "remix",
    "instrumental",
    "acoustic",
    "acoustique",
    "nightcore",
    "sped up",
    "slowed",
    "reverb",
    "8d",
    "extended",
    "bass boosted",
    "piano version",
)


# What names a member's upload of a track rather than the artist's own.
_FAN_UPLOAD = re.compile(
    r"\b(lyrics?|paroles|letra|sub|subtitulada|traduction|translated|traducao|"
    r"tiktok|sped|nightcore)\b"
)


def normalize(text: str) -> str:
    """Lower case, no accents, no punctuation, single spaces."""
    text = unicodedata.normalize("NFKD", text)
    text = "".join(c for c in text if not unicodedata.combining(c)).lower()
    text = text.replace("&", " and ")
    text = re.sub(r"[^\w\s]", " ", text)
    return " ".join(text.split())


def core_title(title: str) -> str:
    """A title without what names a version: ``Song (feat. X) - 2011 Remaster`` → ``song``."""
    title = re.sub(r"[\(\[][^\)\]]*[\)\]]", " ", title)  # (feat. X), [Official Video]
    title = re.split(r"\s[-–—|]\s", title)[0] if " - " in title or " – " in title else title
    return normalize(title)


def _other_version(track: MirrorTrack, candidate: Candidate) -> bool:
    """The candidate names a version (live, remix…) the Spotify track doesn't."""
    wanted = normalize(track.name)
    found = normalize(candidate.title)
    return any(
        re.search(rf"\b{word}\b", found) and not re.search(rf"\b{word}\b", wanted)
        for word in _OTHER_VERSIONS
    )


def _title_matches(track: MirrorTrack, candidate: Candidate) -> bool:
    wanted = core_title(track.name)
    if not wanted:
        return False
    found = normalize(candidate.title)
    found_core = core_title(candidate.title)
    # "Artist - Song (Official Video)": the song is after the dash.
    after_dash = normalize(re.split(r"\s[-–—|]\s", candidate.title, maxsplit=1)[-1])
    return (
        wanted in (found, found_core)
        or wanted == core_title(after_dash)
        or re.search(rf"(^|\s){re.escape(wanted)}(\s|$)", found) is not None
    )


def _artist_score(track: MirrorTrack, candidate: Candidate) -> int:
    """2 when one of the artists is credited, 1 when only named in the title, else 0."""
    wanted = [normalize(a) for a in track.artists if normalize(a)]
    if not wanted:
        return 1
    credited = [normalize(a) for a in candidate.artists]
    if any(w == c or w in c or (c and c in w) for w in wanted for c in credited):
        return 2
    title = normalize(candidate.title)
    if any(re.search(rf"(^|\s){re.escape(w)}(\s|$)", title) for w in wanted):
        return 1
    return 0


def score(track: MirrorTrack, candidate: Candidate) -> int | None:
    """How well *candidate* matches *track*; ``None`` when it isn't the same recording."""
    if not candidate.target_id or not _title_matches(track, candidate):
        return None
    if _other_version(track, candidate):
        return None
    artist = _artist_score(track, candidate)
    if artist == 0:
        return None
    points = artist * 2
    if track.duration_s and candidate.duration_s:
        gap = abs(track.duration_s - candidate.duration_s)
        if not candidate.video:
            limit = MAX_DURATION_GAP
        elif candidate.official:
            limit = MAX_OFFICIAL_VIDEO_DURATION_GAP
        else:
            limit = MAX_UPLOAD_DURATION_GAP
        if gap > limit:
            return None
        points += 3 if gap <= 3 else 2 if gap <= 10 else 1
    if candidate.official:
        points += 3
    if not candidate.video:
        points += 1
    if not candidate.official and _FAN_UPLOAD.search(normalize(candidate.title)):
        points -= 1  # a lyrics or translation video: the track, but not the artist's
    return points


def pick_match(track: MirrorTrack, candidates: Iterable[Candidate]) -> str | None:
    """The best candidate's id, the first one on a tie (the service's own ranking)."""
    best: tuple[int, str] | None = None
    for candidate in candidates:
        points = score(track, candidate)
        if points is not None and (best is None or points > best[0]):
            best = (points, candidate.target_id)
    return best[1] if best else None


def _version(title: str) -> frozenset[str]:
    """What names a title's version: ``Song (Kungs Remix)`` → ``{"kungs", "remix"}``."""
    whole = normalize(title)
    words = {w for w in _OTHER_VERSIONS if re.search(rf"\b{w}\b", whole)}
    parts = re.findall(r"[\(\[]([^\)\]]*)[\)\]]", title) + re.split(r"\s[-–—|]\s", title)[1:]
    for part in map(normalize, parts):
        if any(re.search(rf"\b{w}\b", part) for w in _OTHER_VERSIONS):
            words.update(part.split())
    return frozenset(words - {"version", "the", "official", "video", "audio", "music"})


def same_song(track: MirrorTrack, other: MirrorTrack, *, video: bool = False) -> bool:
    """Whether *other*, found on a service, is the recording *track* is.

    Stricter than :func:`score`, which picks the best of a search: a remix is
    only itself. *video*: *other* is a video, whose length may differ.
    """
    if track.isrc and track.isrc == other.isrc:
        return True
    candidate = Candidate("?", other.name, other.artists, other.duration_s, True, video)
    return score(track, candidate) is not None and _version(track.name) == _version(other.name)


# --- Planning ---------------------------------------------------------------


def tracks_digest(spotify_ids: Iterable[str]) -> str:
    """Names the playlist's content (in any order): an unchanged playlist needs no run."""
    return hashlib.sha256("\n".join(sorted(spotify_ids)).encode()).hexdigest()


def plan_sync(
    wanted: Collection[str],
    present: Sequence[PresentItem],
    *,
    left: Mapping[str, datetime | None] | None = None,
    retired: Collection[str] = (),
    ignored: Collection[str] = (),
) -> SyncPlan:
    """What to add to and remove from the service's playlist, and what is new in it.

    *wanted* are the service's ids of the playlist's songs, in order; *left*
    those of the songs that left it, and when (``None``: before the bot kept
    the date); *retired* the matches an admin replaced; *ignored* the entries
    the bot looked at and leaves alone.
    """
    left = left or {}
    wanted = list(dict.fromkeys(wanted))
    wanted_set = set(wanted)
    seen: set[str] = set()
    plan = SyncPlan()
    for item in present:
        target = item.target_id
        if target in wanted_set:
            if target in seen:
                plan.remove.append(item)  # a second copy
            seen.add(target)
        elif target in left:
            left_at = left[target]
            again = left_at and item.added_at and item.added_at > left_at + READDED_AFTER
            if not again:
                plan.remove.append(item)
            elif target not in ignored:
                plan.new.append(item)
        elif target in retired:
            plan.remove.append(item)
        elif target not in ignored:
            plan.new.append(item)
    plan.add = [target for target in wanted if target not in seen]
    return plan


def next_youtube_quota_reset(now: datetime) -> datetime:
    """The next midnight in California, when YouTube's daily quota starts again (UTC)."""
    local = now.astimezone(_PACIFIC)
    tomorrow = (local + timedelta(days=1)).date()
    midnight = datetime(tomorrow.year, tomorrow.month, tomorrow.day, tzinfo=_PACIFIC)
    return midnight.astimezone(now.tzinfo)


# --- A run --------------------------------------------------------------------


def _is_due(match: dict[str, Any], now: datetime) -> bool:
    """A song to search for (again): never searched, or not found long enough ago.

    One an admin chose by hand (``manual``, even "on no service") is never searched again.
    """
    if match.get("target_id") or match.get("manual"):
        return False
    retry_at = match.get("retry_at")
    return not isinstance(retry_at, datetime) or retry_at <= now


def _on_hold(put: Mapping[str, Any] | None, now: datetime) -> bool:
    """A track put on the copy not long ago, that the service didn't show since."""
    at = (put or {}).get("at")
    if not put or not isinstance(at, datetime):
        return False
    tries = min(int(put.get("n") or 1), 8)
    return now - at < min(PUT_AGAIN_AFTER * 4 ** (tries - 1), PUT_AGAIN_AT_MOST)


def _left_targets(
    service: str,
    playlist: Collection[str],
    stored: Mapping[str, Mapping[str, Any]],
    removed: Mapping[str, datetime],
) -> tuple[dict[str, datetime | None], dict[str, str]]:
    """The service's ids of the songs no longer in the playlist: when each left, its song."""
    left: dict[str, datetime | None] = {}
    songs: dict[str, str] = {}
    gone = [s for s in {**stored, **removed} if s not in playlist]
    for song_id, target in targets_on(service, gone, stored).items():
        if not target:
            continue
        at, known = removed.get(song_id), left.get(target)
        if target not in left or (at and (known is None or at > known)):
            left[target] = at
            songs[target] = song_id
    return left, songs


async def sync_mirror(
    store: MirrorStore,
    target: MirrorTarget,
    tracks: Sequence[MirrorTrack],
    *,
    now: datetime,
    title: Callable[[], Awaitable[str]] | None = None,
    description: str = "",
    fill_isrc: Callable[[MirrorTrack], Awaitable[MirrorTrack]] | None = None,
    playlist_id: str | None = None,
) -> MirrorReport:
    """Bring the service's copy of the playlist in line with *tracks* (in order).

    With *playlist_id* the copy is that playlist, which the bot didn't make
    (Spotify's); else it is one the bot creates on the connected account, named
    by *title*. *fill_isrc* completes a song stored before its ISRC was kept.
    Raises what the service raises, after storing a quota pause.
    """
    service = target.service
    report = MirrorReport(service)
    started = time.monotonic()
    state = await store.mirror_state(service) or {}
    paused_until = state.get("paused_until")
    if isinstance(paused_until, datetime) and paused_until > now:
        report.skipped = "quota"
        return report
    if playlist_id and state.get("playlist_id") != playlist_id:
        await store.set_mirror_playlist(service, "", "", playlist_id)
        state = {"playlist_id": playlist_id}

    try:
        playlist = [t.spotify_id for t in tracks]
        digest = tracks_digest(playlist)
        # Read before the content: a change made meanwhile is seen at the next run.
        version = await target.version(state["playlist_id"]) if state.get("playlist_id") else None
        checked_at = state.get("checked_at")
        if (
            state.get("playlist_id")
            and state.get("synced") == digest
            and state.get("version") == version
            and isinstance(checked_at, datetime)
            and now - checked_at < target.check_every
            and not state.get("last_error")  # a full run clears it
        ):
            report.skipped = "à jour"
            return report

        if playlist_id:
            present = await target.list_items(playlist_id)
        else:
            account_id, account_name = await target.account()
            playlist_id = (
                state.get("playlist_id") if state.get("account_id") == account_id else None
            )
            if playlist_id and state.get("account_name") != account_name:
                await store.set_mirror_account_name(service, account_name)
            if not playlist_id:
                name = await title() if title else ""
                playlist_id = await target.create_playlist(name, description)
                await store.set_mirror_playlist(service, account_id, account_name, playlist_id)
                state = {}
                report.created = True
            try:
                # A new playlist is empty, and not read: YouTube answers "not found" for
                # a moment, which would forget it and make another one at each run.
                present = [] if report.created else await target.list_items(playlist_id)
            except PlaylistGone:
                # Made again at the next run, with everything in it.
                await store.forget_mirror_playlist(service, playlist_id)
                report.skipped = "playlist supprimée"
                return report
        report.present = list(present)

        stored = await store.mirror_matches(service)
        due = [
            t
            for t in tracks
            if not native_target(service, t.spotify_id)
            and _is_due(stored.get(t.spotify_id, {}), now)
        ]
        for track in due[:MATCH_PER_RUN]:
            if fill_isrc is not None and not track.isrc:
                track = await fill_isrc(track)
            found = await target.find(track)
            retry_at = None if found else now + RETRY_UNMATCHED
            await store.save_mirror_match(service, track, found, retry_at)
            stored[track.spotify_id] = {
                **stored.get(track.spotify_id, {}),
                "target_id": found,
                "retry_at": retry_at,
            }
            if found:
                report.matched += 1
            else:
                report.unmatched += 1

        targets = targets_on(service, playlist, stored)
        song_of: dict[str, str] = {}
        for song_id, target_id in targets.items():
            if target_id:
                song_of.setdefault(target_id, song_id)
        left, left_song = _left_targets(service, set(playlist), stored, await store.removed_songs())
        plan = plan_sync(
            list(song_of),
            present,
            left=left,
            retired={str(t) for doc in stored.values() for t in doc.get("retired") or ()},
            ignored=set(state.get("ignored") or ()),
        )
        if not playlist:
            # Nothing in the playlist: a new server, or a lost database. Only what
            # is known to have left is removed, never a whole copy.
            plan.remove = [item for item in plan.remove if left.get(item.target_id)]
        report.new = plan.new

        in_place = {song_of[i.target_id] for i in present if i.target_id in song_of}
        before = {song_id for song_id in state.get("placed") or () if targets.get(song_id)}
        lost = len(before - in_place)
        if lost > max(MAX_SUDDEN_LOSS, len(before) // 5) and state.get("suspect") != len(in_place):
            await store.suspect_mirror_loss(service, len(in_place))
            report.new = []
            report.skipped = f"{lost} titres disparus d'un coup, à confirmer"
            return report

        # From before the bot kept the dates: from now on, adding them again counts.
        undated = {
            left_song[i.target_id] for i in plan.remove if left.get(i.target_id, now) is None
        }
        if undated:
            await store.record_past_removals(undated, now)

        budget = target.max_writes
        if plan.remove:
            removing = plan.remove[:budget]
            await target.remove(playlist_id, removing)
            report.removed = len(removing)
            budget -= len(removing)
        puts: Mapping[str, Any] = state.get("puts") or {}
        to_add = [t for t in plan.add if not _on_hold(puts.get(t), now)]
        put: dict[str, int] = {}
        added: set[str] = set()
        if to_add and budget > 0:
            adding = to_add[:budget]
            songs = [song_of[t] for t in adding]
            try:
                refused = set(await target.add(playlist_id, adding))
            finally:
                # One removed from the playlist meanwhile isn't someone adding it again.
                done = now + timedelta(seconds=time.monotonic() - started)
                await store.postpone_removals(songs, done)
            report.added = len(adding) - len(refused)
            added = {song_of[t] for t in adding if t not in refused}
            report.put_back = [song_id for song_id in songs if song_id in before & added]
            put = {t: int((puts.get(t) or {}).get("n") or 0) + 1 for t in adding}
            by_id = {t.spotify_id: t for t in tracks}
            for target_id in refused:
                song_id = song_of[target_id]
                if not native_target(service, song_id):
                    # Gone or blocked since it was matched: searched again later.
                    await store.save_mirror_match(
                        service, by_id[song_id], None, now + RETRY_UNMATCHED
                    )
        shown = {item.target_id for item in present}
        seen = [t for t in puts if t in shown or t not in song_of]
        if put or seen:
            await store.record_mirror_puts(service, put, seen, now)

        # A second copy removed can take the first with it (Deezer removes both):
        # the next run reads the playlist again rather than trust it.
        removed_wanted = any(item.target_id in song_of for item in plan.remove)
        report.complete = (
            len(due) <= MATCH_PER_RUN
            and len(plan.remove) + len(to_add) <= target.max_writes
            and not removed_wanted
            and not plan.new
        )
        if report.complete:
            placed = sorted(in_place | added)
            await store.mark_mirror_synced(service, digest, now, version=version, placed=placed)
        return report
    except QuotaExceeded as e:
        await store.pause_mirror(service, e.until)
        raise


__all__ = [
    "MATCH_PER_RUN",
    "RETRY_UNMATCHED",
    "Candidate",
    "MirrorReport",
    "MirrorStore",
    "MirrorTarget",
    "MirrorTrack",
    "PlaylistGone",
    "PresentItem",
    "QuotaExceeded",
    "SyncPlan",
    "core_title",
    "next_youtube_quota_reset",
    "normalize",
    "pick_match",
    "plan_sync",
    "same_song",
    "score",
    "sync_mirror",
    "tracks_digest",
]
