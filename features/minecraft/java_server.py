"""Finding a guild's Minecraft server to ask for its status (no Discord)."""

from __future__ import annotations

import asyncio

from mcstatus import JavaServer

from features.minecraft.settings import MinecraftSettings
from src.core import logging as logutil
from src.core.private_network import connect_host

logger = logutil.init_logger(__name__)


async def find_java_server(guild_id: object, settings: MinecraftSettings) -> JavaServer:
    """The server its settings name: the public name first (its SRV record), else the IP.

    The host the lookup ends on is checked for *guild_id*, just before the
    caller connects: ``PrivateAddressError`` when it may not use a private one.
    """
    # mcstatus' lookup is a blocking call (DNS): off the loop.
    server = None
    if settings.address:
        try:
            server = await asyncio.to_thread(JavaServer.lookup, settings.address)
        except Exception as e:  # noqa: BLE001 — the IP and port are the fallback
            logger.info("Could not find Minecraft server at %s: %s", settings.address, e)
            if not settings.ip:
                raise
    if server is None:
        server = JavaServer(settings.ip, settings.port)
    await connect_host(guild_id, server.address.host, server.address.port)
    return server


__all__ = ["find_java_server"]
