"""Links to the dashboard's pages, for the messages the bot sends."""

from typing import Any


def dashboard_link(global_config: dict[str, Any], path: str) -> str:
    """*path* (``#/global``…) on the dashboard, or ``""`` when it is off or has no address."""
    webui = global_config.get("webui") or {}
    base = str(webui.get("baseUrl") or "").strip().rstrip("/")
    if not webui.get("enabled") or not base:
        return ""
    return f"{base}/{path}"
