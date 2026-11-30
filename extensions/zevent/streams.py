"""Twitch API helpers: categorise streamers by location and count viewers."""

from datetime import timedelta
from typing import Any

from features.zevent.streams import UNKNOWN_VIEWERS, categorize, viewers_by_location
from src.core import clock
from src.core import logging as logutil
from src.core.logging import log_failure

from ._base import ZeventBase
from ._common import UPDATE_INTERVAL

logger = logutil.init_logger(__name__)

# One Twitch poll serves every consumer within a refresh cycle. Half the
# refresh interval guarantees exactly one poll per cycle: long enough for the
# second consumer to reuse it, short enough never to span two cycles.
_SNAPSHOT_TTL = timedelta(seconds=max(UPDATE_INTERVAL / 2, 1))


class StreamsMixin(ZeventBase):
    """Resolve stream status via the Twitch API and aggregate viewer counts."""

    def _get_stream_total_count(self, streams: dict, location: str) -> int:
        totals = streams.get("_totals", {})
        if isinstance(totals, dict):
            count = totals.get(location, 0)
            return count if isinstance(count, int) else 0
        return 0

    async def _refresh_stream_snapshot(self, streams: list[dict]) -> dict[str, int]:
        """Poll Twitch once per cycle for who is live and how many watch them.

        ``categorize_streams`` and ``get_viewers_by_location`` both need this
        and used to fetch it separately, doubling the Twitch traffic for
        identical data. They now share one snapshot.
        """
        now = clock.now()
        if self._stream_snapshot_time and now - self._stream_snapshot_time < _SNAPSHOT_TTL:
            return self._stream_viewers

        logins = list({stream.get("twitch", "") for stream in streams if stream.get("twitch")})
        viewers: dict[str, int] = {}
        if self.twitch is None:  # the callers check first
            return viewers
        batch_size = 100
        for i in range(0, len(logins), batch_size):
            batch = logins[i : i + batch_size]
            async for stream in self.twitch.get_streams(user_login=batch):
                viewers[stream.user_login.lower()] = stream.viewer_count

        self._stream_viewers = viewers
        # Twitch is polled every refresh, so it knows who is live now; the
        # community stats API is cached for minutes and would lag behind.
        self._live_logins = set(viewers)
        self._stream_snapshot_time = now
        return viewers

    async def categorize_streams(self, streams: list[dict]) -> dict[str, dict[str, Any]]:
        """The streamers by location (``StreamerInfo`` by name), plus ``_totals`` (counts)."""
        if not streams or not self.twitch:
            return categorize([], {}, set())
        # zevent.fr no longer ships a ``location`` on its live entries; the
        # LAN/remote split comes from the stats API, keyed by Twitch login/id.
        await self._ensure_participant_cache()
        try:
            await self._refresh_stream_snapshot(streams)
            return categorize(streams, self._location_index, self._live_logins)
        except Exception as e:
            log_failure(logger, f"Error categorizing streams: {e}")
            return categorize([], {}, set())

    async def get_viewers_by_location(self, streams: list[dict]) -> dict[str, str]:
        """Viewer counts split between LAN / Online participants."""
        if not streams or not self.twitch:
            return dict(UNKNOWN_VIEWERS)
        try:
            await self._ensure_participant_cache()
            viewers = await self._refresh_stream_snapshot(streams)
            return viewers_by_location(streams, self._location_index, viewers)
        except Exception as e:
            log_failure(logger, f"Error getting viewers by location: {e}")
            return dict(UNKNOWN_VIEWERS)
