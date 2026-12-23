"""Which servers may point the bot at its private network.

A server's settings name services of its own (Shlink, Uptime Kuma, a game
server). The bot reaches them from where it runs, so an address there may only
be a public one, unless a developer listed the server in the global section
``network`` (``privateNetworkServers``): the services of the bot's own host or
local network then answer it.

HTTP clients go through :func:`src.core.http.guild_request`; a client with a
socket of its own (SFTP, a game server's status) asks :func:`connect_host`.
"""

from __future__ import annotations

import asyncio
import socket

from src.core.config import global_config
from src.core.errors import IntegrationError
from src.core.urls import is_public_address

SECTION = "network"
SETTING = "privateNetworkServers"
DNS_TIMEOUT_SECONDS = 10.0


class PrivateAddressError(IntegrationError):
    """A server that isn't listed named an address of the private network.

    The message is ours, in French, and never repeats what the name resolved to.
    """

    def __init__(self) -> None:
        super().__init__(
            "Cette adresse est sur un réseau privé. Enregistre une adresse publique, ou "
            "demande au développeur du bot d'autoriser ton serveur."
        )


def private_network_allowed(guild_id: object) -> bool:
    """Whether a developer let *guild_id* use the private network, read at each call."""
    section = global_config().get(SECTION)
    listed = section.get(SETTING) if isinstance(section, dict) else None
    return isinstance(listed, list) and str(guild_id) in {str(g).strip() for g in listed}


async def connect_host(guild_id: object, host: str, port: int) -> str:
    """Where to connect for *host*, an address of *guild_id*'s settings.

    *host* itself for a listed server. For any other, one of the public IP
    addresses it resolves to (IPv4 first): connecting to that address, not to
    the name again, leaves no room for a DNS answer that changes in between.
    Raises :class:`PrivateAddressError` when none is public, ``OSError`` when
    the name doesn't resolve (in time).
    """
    if private_network_allowed(guild_id):
        return host
    loop = asyncio.get_running_loop()
    found = await asyncio.wait_for(
        loop.getaddrinfo(host.strip("[]"), port, type=socket.SOCK_STREAM), DNS_TIMEOUT_SECONDS
    )
    found.sort(key=lambda info: info[0] != socket.AF_INET)
    for *_, address in found:
        if is_public_address(str(address[0])):
            return str(address[0])
    raise PrivateAddressError()


__all__ = ["PrivateAddressError", "connect_host", "private_network_allowed"]
