"""Copies of the Spotify playlist on other services (YouTube, Deezer). No Discord.

The server's Spotify playlist stays the reference. Each other service gets a
playlist the bot creates on the account the server connected, and each run of
:func:`sync_mirror` brings it in line: tracks added on Spotify are found on the
service and added, tracks removed from Spotify are removed there too.

What the bot knows about a mirror lives in two collections of the guild's
database (``SpotifyRepository``): ``mirror_state`` (one document per service:
the playlist it created, on which account, when it last matched Spotify, a
quota pause) and ``mirror_tracks`` (one per service and Spotify track: the
service's id for it, or none found yet and when to search again). The
service's playlist itself is read at each run that has something to do, so a
run cut short (a crash, a quota) is finished by the next one without adding a
track twice.

Only what the bot put there is removed: a track someone added by hand on the
service's playlist stays. An admin can choose a track's match by hand from the
dashboard (``routes/spotify_mirror.py``): it is never searched again, and the
one it replaces (``retired``) is removed from the copy.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from collections.abc import Awaitable, Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Protocol
from zoneinfo import ZoneInfo

# Spotify tracks searched per service and run: the searches are polite, and a
# first copy of a long playlist spreads over a few runs.
MATCH_PER_RUN = 25
# A track the service doesn't have is searched for again after this long.
RETRY_UNMATCHED = timedelta(days=7)
# An up-to-date mirror is still read once a day, to put back what was removed by hand.
FULL_CHECK_EVERY = timedelta(days=1)
# How far a candidate's length may be from Spotify's, in seconds: an artist's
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
    """A track of the Spotify playlist, as the mirrors need it."""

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
    """An entry of the service's playlist: its own id, and the track it holds."""

    item_id: str
    target_id: str


@dataclass
class SyncPlan:
    """What a run changes on the service."""

    add: list[str] = field(default_factory=list)
    remove: list[PresentItem] = field(default_factory=list)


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


class MirrorTarget(Protocol):
    """One service the playlist is copied to (``features/spotify/mirror_targets.py``)."""

    service: str
    # Changes (an add or a removal) per run: YouTube charges each against a daily quota.
    max_writes: int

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
    def mark_mirror_synced(self, service: str, digest: str, at: datetime) -> Awaitable[None]: ...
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


# --- Planning ---------------------------------------------------------------


def tracks_digest(spotify_ids: Iterable[str]) -> str:
    """Names the playlist's content (in any order): an unchanged playlist needs no run."""
    return hashlib.sha256("\n".join(sorted(spotify_ids)).encode()).hexdigest()


def plan_sync(
    desired: Sequence[str],
    matches: dict[str, str | None],
    present: Sequence[PresentItem],
    known_targets: set[str],
) -> SyncPlan:
    """What to add to and remove from the service's playlist.

    *desired* is the Spotify playlist in order, *matches* the service's id for
    each Spotify track (``None``: not found), *present* the service's playlist
    and *known_targets* every id the bot ever matched. Only an entry the bot
    could have added (in *known_targets*) is removed: one no longer wanted, or
    a second copy of a wanted one.
    """
    wanted: list[str] = []
    for spotify_id in desired:
        target = matches.get(spotify_id)
        if target and target not in wanted:
            wanted.append(target)
    wanted_set = set(wanted)
    seen: set[str] = set()
    plan = SyncPlan()
    for item in present:
        if item.target_id in wanted_set:
            if item.target_id in seen:
                plan.remove.append(item)  # a second copy
            seen.add(item.target_id)
        elif item.target_id in known_targets:
            plan.remove.append(item)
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
    """A Spotify track to search for (again): never searched, or not found long enough ago.

    One an admin chose by hand (``manual``, even "on no service") is never searched again.
    """
    if match.get("target_id") or match.get("manual"):
        return False
    retry_at = match.get("retry_at")
    return not isinstance(retry_at, datetime) or retry_at <= now


async def sync_mirror(
    store: MirrorStore,
    target: MirrorTarget,
    tracks: Sequence[MirrorTrack],
    *,
    now: datetime,
    title: Callable[[], Awaitable[str]],
    description: str,
    fill_isrc: Callable[[MirrorTrack], Awaitable[MirrorTrack]] | None = None,
) -> MirrorReport:
    """Bring the service's copy of the playlist in line with *tracks* (Spotify's order).

    *title* names a playlist to create (the Spotify playlist's own name),
    *fill_isrc* completes a track stored before its ISRC was kept. Raises what
    the service raises, after storing a quota pause.
    """
    service = target.service
    report = MirrorReport(service)
    state = await store.mirror_state(service) or {}
    paused_until = state.get("paused_until")
    if isinstance(paused_until, datetime) and paused_until > now:
        report.skipped = "quota"
        return report
    digest = tracks_digest(t.spotify_id for t in tracks)
    checked_at = state.get("checked_at")
    if (
        state.get("playlist_id")
        and state.get("synced") == digest
        and isinstance(checked_at, datetime)
        and now - checked_at < FULL_CHECK_EVERY
    ):
        report.skipped = "à jour"
        return report

    try:
        account_id, account_name = await target.account()
        playlist_id = state.get("playlist_id") if state.get("account_id") == account_id else None
        if playlist_id and state.get("account_name") != account_name:
            await store.set_mirror_account_name(service, account_name)
        if not playlist_id:
            playlist_id = await target.create_playlist(await title(), description)
            await store.set_mirror_playlist(service, account_id, account_name, playlist_id)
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

        stored = await store.mirror_matches(service)
        due = [t for t in tracks if _is_due(stored.get(t.spotify_id, {}), now)]
        for track in due[:MATCH_PER_RUN]:
            if fill_isrc is not None and not track.isrc:
                track = await fill_isrc(track)
            found = await target.find(track)
            retry_at = None if found else now + RETRY_UNMATCHED
            await store.save_mirror_match(service, track, found, retry_at)
            stored[track.spotify_id] = {"target_id": found, "retry_at": retry_at}
            if found:
                report.matched += 1
            else:
                report.unmatched += 1

        matches = {sid: doc.get("target_id") for sid, doc in stored.items()}
        # What the bot may have put there: every match, and those an admin replaced.
        known = {target_id for target_id in matches.values() if target_id}
        for doc in stored.values():
            known.update(str(t) for t in doc.get("retired") or ())
        plan = plan_sync([t.spotify_id for t in tracks], matches, present, known)
        budget = target.max_writes
        if plan.remove:
            removing = plan.remove[:budget]
            await target.remove(playlist_id, removing)
            report.removed = len(removing)
            budget -= len(removing)
        if plan.add and budget > 0:
            adding = plan.add[:budget]
            refused = set(await target.add(playlist_id, adding))
            report.added = len(adding) - len(refused)
            by_target = {t: sid for sid, t in matches.items() if t}
            by_id = {t.spotify_id: t for t in tracks}
            for target_id in refused:
                spotify_id = by_target.get(target_id)
                if spotify_id in by_id:
                    # Gone or blocked since it was matched: searched again later.
                    await store.save_mirror_match(
                        service, by_id[spotify_id], None, now + RETRY_UNMATCHED
                    )

        # A second copy removed can take the first with it (Deezer removes both):
        # the next run reads the playlist again rather than trust it.
        wanted = {matches.get(t.spotify_id) for t in tracks} - {None}
        removed_wanted = any(item.target_id in wanted for item in plan.remove)
        report.complete = (
            len(due) <= MATCH_PER_RUN
            and len(plan.remove) + len(plan.add) <= target.max_writes
            and not removed_wanted
        )
        if report.complete:
            await store.mark_mirror_synced(service, digest, now)
        return report
    except QuotaExceeded as e:
        await store.pause_mirror(service, e.until)
        raise


__all__ = [
    "FULL_CHECK_EVERY",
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
    "score",
    "sync_mirror",
    "tracks_digest",
]
