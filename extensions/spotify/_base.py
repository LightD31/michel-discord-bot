"""What the Spotify mixins share: the extension's client, and its state helpers.

Both mixins derive from :class:`SpotifyBase`, so mypy checks them against
what ``SpotifyExtension`` provides. The attribute is an annotation and the
methods are declared under ``TYPE_CHECKING``: nothing here exists at run
time, so the real methods (and the MRO) are those of the extension.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any

from interactions import Client, Task

from ._common import ServerData


class SpotifyBase:
    bot: Client
    randomvote: Task  # daily.py
    _daily_retries: dict[str, asyncio.Task[None]]  # guild id → its pending daily retry

    if TYPE_CHECKING:
        # __init__.py
        def get_server(self, guild_id: Any) -> ServerData: ...
        async def ensure_state(self, server: ServerData) -> None: ...
        async def save_voteinfos(self, server: ServerData) -> None: ...
        async def save_snapshot(self, server: ServerData) -> None: ...
        async def save_reminders(self, server: ServerData) -> None: ...

        # playlist.py
        async def _check_playlist_changes_for_server(self, server: ServerData) -> None: ...
        async def _adopt(
            self, server: ServerData, service: str, song: dict[str, Any], target_id: str
        ) -> None: ...
        async def _announce_added(
            self, server: ServerData, channel: Any, song: dict[str, Any]
        ) -> None: ...

        # mirror.py
        async def mirror_links(self, server: ServerData) -> list[tuple[str, str]]: ...
