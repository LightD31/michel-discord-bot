"""A guild's feeds, as its ``moduleRss.rssFeeds`` setting lists them."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any


def iter_feeds(settings: dict[str, Any]) -> Iterator[tuple[str, dict[str, Any]]]:
    """Yield ``(feed_id, feed_cfg)`` from a guild's ``rssFeeds`` (a bare URL counts as one)."""
    raw = settings.get("rssFeeds")
    if not isinstance(raw, dict):
        return
    for feed_id, cfg in raw.items():
        if not feed_id:
            continue
        if isinstance(cfg, dict):
            yield str(feed_id), cfg
        elif isinstance(cfg, str):
            # Shorthand: value is just a URL.
            yield str(feed_id), {"url": cfg}


__all__ = ["iter_feeds"]
