"""Backups on the global page (P45): the list, and « Sauvegarder maintenant ».

``GET /api/backups`` lists the complete backups under the ``backup`` section's
folder, newest first: when, how big, how many databases and documents (from
each manifest). ``POST /api/backups/run`` takes one now, as ``/sauvegarde``
does, with the configured retention, on the bot loop (MongoDB's client lives
there). Developer tier, as the global page. Nothing in a backup is readable
or downloadable from here; restoring stays ``scripts/restore_backup.py``
(RUNBOOK).
"""

from __future__ import annotations

import asyncio
from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from src.core import backup_format, clock
from src.core import logging as logutil
from src.core.config import config_store
from src.core.db import mongo_manager
from src.webui import audit
from src.webui.context import WebUIContext

logger = logutil.init_logger("webui.routes.backups")

# A backup walks every database: far longer than an ordinary bot call.
BACKUP_TIMEOUT_SECONDS = 600.0


def backup_settings() -> tuple[str, int]:
    """The ``backup`` section's folder and retention, as the extension reads them."""
    section = config_store.get().get("config", {}).get("backup")
    section = section if isinstance(section, dict) else {}
    folder = str(section.get("backupDir") or backup_format.DEFAULT_BACKUP_DIR)
    try:
        keep = max(1, int(section.get("maxBackups", backup_format.DEFAULT_MAX_BACKUPS)))
    except (TypeError, ValueError):
        keep = backup_format.DEFAULT_MAX_BACKUPS
    return folder, keep


def _size(folder: Path) -> int:
    return sum(f.stat().st_size for f in folder.rglob("*") if f.is_file())


def list_backups(root: Path) -> list[dict[str, Any]]:
    """The complete backups under *root*, newest first (blocking: run it in a thread)."""
    if not root.is_dir():
        return []
    found = []
    for folder in sorted(root.iterdir(), key=lambda p: p.name, reverse=True):
        if not backup_format.is_backup_folder(folder):
            continue
        try:
            databases = backup_format.read_manifest(folder).get("databases") or {}
        except (ValueError, OSError):
            continue
        stamp = datetime.strptime(folder.name, backup_format.BACKUP_TIMESTAMP_FORMAT)
        found.append(
            {
                "name": folder.name,
                "at": stamp.replace(tzinfo=clock.LOCAL_TZ).isoformat(),
                "size": _size(folder),
                "databases": len(databases),
                "documents": sum(sum(c.values()) for c in databases.values()),
            }
        )
    return found


async def backup_now() -> str:
    folder, keep = backup_settings()
    return await mongo_manager.backup_all(backup_dir=folder, max_backups=keep)


def create_router(ctx: WebUIContext) -> APIRouter:
    router = APIRouter()

    @router.get("/api/backups")
    async def api_backups(request: Request):
        ctx.require_developer(request)
        folder, keep = backup_settings()
        backups = await asyncio.wait_for(asyncio.to_thread(list_backups, Path(folder)), 30)
        return JSONResponse({"keep": keep, "backups": backups})

    @router.post("/api/backups/run")
    async def api_backups_run(request: Request):
        session = ctx.require_developer(request)
        path = await ctx.call_bot(backup_now, what="take a backup", timeout=BACKUP_TIMEOUT_SECONDS)
        logger.info("Backup taken from the dashboard by %s: %s", session.username, path)
        await audit.record(None, session, "backup.run", target=Path(path).name)
        return JSONResponse({"name": Path(path).name})

    return router
