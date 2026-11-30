"""Tests for the HTTP retry backoff schedule."""

from src.core.http import _MAX_BACKOFF_SECONDS, _backoff_delay


def test_backoff_grows_exponentially():
    # Jitter adds at most `pause` on top of the exponential base.
    for attempt, base in [(0, 1), (1, 2), (2, 4), (3, 8)]:
        delay = _backoff_delay(1, attempt)
        assert base <= delay <= base + 1


def test_backoff_is_capped():
    delay = _backoff_delay(10, 10)  # 10 * 2**10 ≫ cap
    assert delay <= _MAX_BACKOFF_SECONDS + 10


class _Response:
    status = 200

    def __init__(self, body: bytes):
        self.body = body

    async def read(self):
        return self.body

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


async def test_fetch_returns_the_raw_bytes_of_an_image(monkeypatch):
    """P49: the Twitch emote cache downloads through fetch(), its timeout and retries."""
    from src.core import http

    class Session:
        def get(self, url, **kwargs):
            return _Response(b"\x89PNG")

    async def session():
        return Session()

    monkeypatch.setattr(http.http_client, "session", session)
    assert (
        await http.fetch("https://static-cdn.example/emote.png", return_type="bytes") == b"\x89PNG"
    )


async def test_an_emote_is_written_off_the_loop(monkeypatch, tmp_path):
    import extensions.twitch.emotes as emotes

    async def fetch(url, return_type="text"):
        assert return_type == "bytes"
        return b"\x89PNG"

    monkeypatch.setattr(emotes, "fetch", fetch)
    monkeypatch.setattr(emotes, "EMOTE_CACHE_DIR", str(tmp_path))
    path = await emotes.EmotesMixin.download_emote_image(None, "e1", "https://x/e.png", "zerator")
    assert path == str(tmp_path / "zerator_e1.png")
    assert (tmp_path / "zerator_e1.png").read_bytes() == b"\x89PNG"
    assert await emotes.EmotesMixin.download_emote_image(None, "e2", None, "zerator") is None
