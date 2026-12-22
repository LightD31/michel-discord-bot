"""The public services the bot calls, at the address each one publishes.

The only file where an endpoint may be written down
(``tests/test_no_hardcoded_urls.py``). Each one is the ``default`` of a
``ui(..., "url")`` field, so a config can still name another address, and a
client reads its setting through :func:`url_or_default`.

Only an address that is the same for everyone belongs here. One that depends on
the deployment (Shlink, Uptime Kuma, the VLR.gg API), on an edition (the
Olympics, a Streamlabs team) or whose absence is what turns a feature off
(ZeratoR 24/7) stays a setting with no default.
"""

from collections.abc import Mapping
from typing import Any

from src.core.config import global_config

YOUTUBE_API = "https://www.googleapis.com/youtube/v3"
GOOGLE_AUTH = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN = "https://oauth2.googleapis.com/token"  # noqa: S105 - an address, not a token
DEEZER_GATEWAY = "https://www.deezer.com/ajax/gw-light.php"
DEEZER_API = "https://api.deezer.com"
OPENROUTER_API = "https://openrouter.ai/api/v1"
NANOGPT_API = "https://nano-gpt.com/api/v1"
RAIDERIO_API = "https://raider.io/api"
ZUNIVERS_API = "https://zunivers-api.zerator.com/public"
ZEVENT_API = "https://zevent.fr/api/"
LOOTSCRAPER_FEEDS = "https://feed.eikowagenknecht.com/"


def url_or_default(settings: Mapping[str, Any], field: str, default: str) -> str:
    """The address saved in *field*, or *default* while it is empty."""
    value = settings.get(field)
    return (value.strip() if isinstance(value, str) else "") or default


def global_url(section: str, field: str, default: str) -> str:
    """The address a developer saved in the global *section*, or *default*, read at use."""
    saved = global_config().get(section)
    return url_or_default(saved if isinstance(saved, dict) else {}, field, default)


__all__ = [
    "DEEZER_API",
    "DEEZER_GATEWAY",
    "GOOGLE_AUTH",
    "GOOGLE_TOKEN",
    "LOOTSCRAPER_FEEDS",
    "NANOGPT_API",
    "OPENROUTER_API",
    "RAIDERIO_API",
    "YOUTUBE_API",
    "ZEVENT_API",
    "ZUNIVERS_API",
    "global_url",
    "url_or_default",
]
