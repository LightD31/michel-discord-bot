"""The 30-second extract under a Spotify poll (extensions/spotify/_common.py).

Spotify now and then serves the embed page without it: a daily vote opened
right after an outage went out without its extract and said nothing about it.
"""

import importlib
import logging
import sys

import aiohttp
import pytest

PAGE = '..."audioPreview":{"url":"https://p.scdn.co/mp3-preview/abc"}...'


class _Response:
    def __init__(self, status, body):
        self.status = status
        self._body = body

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def text(self):
        return self._body

    async def read(self):
        return self._body.encode()


class _Session:
    """Answers each GET with the next outcome: a response, or an exception to raise."""

    def __init__(self, outcomes):
        self.outcomes = list(outcomes)
        self.urls: list[str] = []

    def get(self, url, **kwargs):
        self.urls.append(url)
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome


@pytest.fixture
def common(store_config, monkeypatch):
    store_config({"config": {}, "servers": {}})
    for name in [m for m in sys.modules if m.startswith("extensions.spotify")]:
        sys.modules.pop(name)
    module = importlib.import_module("extensions.spotify._common")
    monkeypatch.setattr(module, "PREVIEW_RETRY_DELAY", 0)
    yield module
    for name in [m for m in sys.modules if m.startswith("extensions.spotify")]:
        sys.modules.pop(name)


@pytest.fixture
def session(common, monkeypatch):
    holder = {}

    async def fake_session():
        return holder["session"]

    monkeypatch.setattr(common.http_client, "session", fake_session)

    def use(*outcomes):
        holder["session"] = _Session(outcomes)
        return holder["session"]

    return use


async def test_a_page_without_the_extract_is_asked_again(common, session):
    fake = session(_Response(200, "no preview here"), _Response(200, PAGE), _Response(200, "mp3"))

    url, file = await common.fetch_audio_preview("t")

    assert url == "https://p.scdn.co/mp3-preview/abc"
    assert file is not None and file.file_name == "preview.mp3"
    assert fake.urls == [
        "https://open.spotify.com/embed/track/t",
        "https://open.spotify.com/embed/track/t",
        "https://p.scdn.co/mp3-preview/abc",
    ]


async def test_no_extract_after_every_attempt_is_logged(common, session, caplog):
    fake = session(*[_Response(429, "slow down")] * common.PREVIEW_ATTEMPTS)
    caplog.set_level(logging.INFO, logger=common.logger.name)

    assert await common.fetch_audio_preview("t") == (None, None)

    assert len(fake.urls) == common.PREVIEW_ATTEMPTS
    assert any("HTTP 429" in r.getMessage() for r in caplog.records)
    (warning,) = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert "t" in warning.getMessage()


async def test_an_outage_costs_the_extract_not_the_post(common, session):
    """It used to raise, and the whole poll with it."""
    session(*[aiohttp.ClientConnectionError("reset")] * common.PREVIEW_ATTEMPTS)

    assert await common.fetch_audio_preview("t") == (None, None)


async def test_a_bug_still_raises(common, session):
    session(ValueError("bug"))

    with pytest.raises(ValueError):
        await common.fetch_audio_preview("t")


async def test_a_failed_download_keeps_the_link(common, session):
    session(*[_Response(200, PAGE), _Response(404, "")] * common.PREVIEW_ATTEMPTS)

    assert await common.fetch_audio_preview("t") == ("https://p.scdn.co/mp3-preview/abc", None)


async def test_the_poll_embed_carries_the_extract(common, session):
    from datetime import UTC, datetime

    session(_Response(200, PAGE), _Response(200, "mp3"))
    track = {
        "id": "t",
        "name": "BANG!!!",
        "external_urls": {"spotify": "https://open.spotify.com/track/t"},
        "artists": [{"name": "EGOIST", "external_urls": {"spotify": "https://a"}}],
        "album": {
            "name": "BANG!!!",
            "external_urls": {"spotify": "https://al"},
            "images": [{"url": "https://i"}],
        },
    }

    embed, file = await common.embed_song(
        song={"added_by": "1"},
        track=track,
        embedtype=common.EmbedType.VOTE,
        time=datetime(2026, 12, 1, 19, tzinfo=UTC),
    )

    assert file is not None
    (title,) = [f for f in embed.fields if f.name == "Titre"]
    assert title.value.endswith("([Écouter un extrait](https://p.scdn.co/mp3-preview/abc))")
