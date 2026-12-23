"""A server's own addresses: public ones only, unless a developer listed the server."""

import ast
import asyncio
import socket
from pathlib import Path
from types import SimpleNamespace

import pytest
from aiohttp import ClientConnectorError, web
from aiohttp.test_utils import TestServer
from fastapi import HTTPException
from webui_fakes import FakeWebUI

import features.minecraft.java_server as java_server
import src.core.http as http_module
import src.core.private_network as private_network
from extensions.minecraft.stats import StatsMixin
from features.minecraft import MinecraftSettings
from src.core.http import guild_request, http_client
from src.core.private_network import PrivateAddressError, connect_host, private_network_allowed
from src.integrations import satisfactory
from src.integrations.shlink import ShlinkClient, ShlinkError
from src.integrations.uptime_kuma import UptimeKumaSettings, fetch_monitor_states
from src.webui.routes import checks
from src.webui.routes import uptime as uptime_routes

ROOT = Path(__file__).resolve().parents[1]
LISTED, OTHER = "1", "2"
SAYS = "réseau privé"


@pytest.fixture(autouse=True)
def servers(store_config):
    """Server 1 is listed, server 2 isn't; both name the same local services."""

    def serve(module: str = "", settings: dict | None = None) -> None:
        store_config(
            {
                "config": {"network": {"privateNetworkServers": [LISTED]}},
                "servers": {g: {module: {"enabled": True, **(settings or {})}} for g in "12"},
            }
        )

    serve()
    return serve


@pytest.fixture
async def local():
    """A service on this machine: ``local(routes)`` → its base URL."""
    started = []

    async def start(routes) -> str:
        app = web.Application()
        for path, handler in routes.items():
            app.router.add_get(path, handler)
        server = TestServer(app)
        await server.start_server()
        started.append(server)
        return str(server.make_url("")).rstrip("/")

    yield start
    for server in started:
        await server.close()
    await http_client.close()


@pytest.fixture
def dns(monkeypatch):
    """``dns(ip, …)``: every name resolves to these addresses."""

    def answer(*ips: str) -> None:
        async def getaddrinfo(_loop, host, port, **_):
            return [
                (socket.AF_INET6 if ":" in ip else socket.AF_INET, None, None, "", (ip, port))
                for ip in ips
            ]

        monkeypatch.setattr(asyncio.BaseEventLoop, "getaddrinfo", getaddrinfo)

    return answer


# ── The list ────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("config", [{}, {"network": None}, {"network": {}}, {"network": {"x": 1}}])
def test_no_server_is_listed_by_default(store_config, config):
    store_config({"config": config})
    assert not private_network_allowed("1")


def test_a_server_is_listed_by_its_id_as_text_or_number():
    assert private_network_allowed(1) and private_network_allowed("1")
    assert not private_network_allowed("2") and not private_network_allowed(None)


def test_a_malformed_list_lists_nobody(store_config):
    store_config({"config": {"network": {"privateNetworkServers": "123"}}})
    assert not private_network_allowed("1") and not private_network_allowed("123")


# ── connect_host: the clients with a socket of their own ────────────────────


async def test_a_listed_server_connects_to_the_host_as_written(monkeypatch):
    assert await connect_host(LISTED, "nas.lan", 22) == "nas.lan"


@pytest.mark.parametrize(
    "host", ["127.0.0.1", "10.0.0.4", "192.168.1.2", "169.254.169.254", "::1", "[::1]", "localhost"]
)
async def test_another_server_is_refused_a_private_host(host):
    with pytest.raises(PrivateAddressError, match=SAYS):
        await connect_host(OTHER, host, 22)


async def test_a_name_is_connected_to_by_the_address_that_was_checked(dns):
    dns("2606:4700:4700::1111", "10.0.0.4", "1.1.1.1")
    assert await connect_host(OTHER, "mc.example", 25565) == "1.1.1.1"  # public, IPv4 first
    dns("10.0.0.4", "fd00::1")
    with pytest.raises(PrivateAddressError):
        await connect_host(OTHER, "mc.example", 25565)


async def test_a_name_that_takes_too_long_gives_up(monkeypatch):
    async def never(*_, **__):
        await asyncio.sleep(60)

    monkeypatch.setattr(asyncio.BaseEventLoop, "getaddrinfo", never)
    monkeypatch.setattr(private_network, "DNS_TIMEOUT_SECONDS", 0.01)
    with pytest.raises(TimeoutError):
        await connect_host(OTHER, "slow.example", 1)


# ── guild_request: the HTTP clients ─────────────────────────────────────────


async def test_only_a_listed_server_reaches_a_local_service(local):
    async def hello(_request):
        return web.Response(text="bonjour")

    base = await local({"/": hello})
    port = base.rsplit(":", 1)[1]
    for url in (base, f"http://localhost:{port}/"):  # an address, and a name
        async with guild_request(LISTED, "GET", url) as response:
            assert await response.text() == "bonjour"
        with pytest.raises(PrivateAddressError, match=SAYS):
            async with guild_request(OTHER, "GET", url):
                pass


async def test_a_public_service_answers_any_server_without_its_redirects(local, monkeypatch):
    async def moved(_request):
        raise web.HTTPFound("/elsewhere")

    base = await local({"/": moved})
    monkeypatch.setattr(http_module, "is_public_address", lambda ip: ip == "127.0.0.1")
    for guild in (LISTED, OTHER):
        async with guild_request(guild, "GET", base) as response:
            assert response.status == 302


async def test_other_failures_keep_their_own_error(monkeypatch):
    monkeypatch.setattr(http_module, "is_public_address", lambda ip: ip == "127.0.0.1")
    with pytest.raises(ClientConnectorError):
        async with guild_request(OTHER, "GET", "http://127.0.0.1:9/"):
            pass
    await http_client.close()


# ── Each client ─────────────────────────────────────────────────────────────


async def test_shlink(local, servers):
    async def health(_request):
        return web.json_response({"shortUrls": {"data": []}})

    async def moved(_request):
        raise web.HTTPFound("/login")

    base = await local({"/rest/v3/short-urls": health})
    servers("moduleShlink", {"shlinkBaseUrl": base, "shlinkApiKey": "k"})
    assert await ShlinkClient(LISTED).list_short_urls()
    with pytest.raises(ShlinkError, match=SAYS):
        await ShlinkClient(OTHER).list_short_urls()

    servers("moduleShlink", {"shlinkBaseUrl": await local({"/{x:.*}": moved}), "shlinkApiKey": "k"})
    with pytest.raises(ShlinkError, match="adresse finale"):
        await ShlinkClient(LISTED).list_short_urls()


async def test_uptime_kuma(local, servers):
    async def metrics(_request):
        return web.Response(text="")

    own = {"uptimeKumaUrl": await local({"/metrics": metrics}), "uptimeKumaApiKey": "k"}
    settings = UptimeKumaSettings.from_section(own)
    with pytest.raises(PrivateAddressError, match=SAYS):
        await fetch_monitor_states(settings, OTHER)

    # The dashboard says it as it is, to the monitors list and to the check.
    router = uptime_routes.create_router(FakeWebUI.with_server(OTHER, {"moduleUptime": own}))
    (route,) = [r for r in router.routes if r.path.endswith("/uptime/monitors")]
    with pytest.raises(HTTPException) as refused:
        await route.endpoint(None, OTHER)
    assert refused.value.status_code == 422 and SAYS in refused.value.detail


async def test_two_servers_on_one_kuma_share_a_read_only_with_the_same_right(monkeypatch, servers):
    import extensions.uptime.tasks as tasks_mod
    from extensions.uptime import UptimeExtension

    servers("moduleUptime", {"uptimeKumaUrl": "http://kuma:3001", "uptimeKumaApiKey": "k"})
    reads = []

    async def fetch(_settings, guild_id):
        reads.append(guild_id)
        if guild_id == OTHER:
            raise PrivateAddressError()
        return {}

    async def apply_states(guild_id, states):
        pass

    monkeypatch.setattr(tasks_mod, "fetch_monitor_states", fetch)
    ext = object.__new__(UptimeExtension)
    ext._alerts_loaded, ext.monitors, ext._poll_failing, ext.kuma_ok = True, {}, set(), set()
    ext.apply_states = apply_states
    await UptimeExtension.poll_kuma.callback(ext)
    assert reads == [LISTED, OTHER] and ext.kuma_ok == {LISTED}


async def test_minecraft_checks_where_the_lookup_ends(monkeypatch):
    """A public name whose SRV record names a private host is a private address."""

    class Server:
        def __init__(self, host, port):
            self.address = SimpleNamespace(host=host, port=port)

        @staticmethod
        def lookup(_address):
            return Server("10.0.0.4", 25565)

    monkeypatch.setattr(java_server, "JavaServer", Server)
    settings = MinecraftSettings.from_config({"minecraftUrl": "mc.example.com"})
    assert (await java_server.find_java_server(LISTED, settings)).address.host == "10.0.0.4"
    with pytest.raises(PrivateAddressError, match=SAYS):
        await java_server.find_java_server(OTHER, settings)


async def test_minecraft_stats_over_sftp(monkeypatch, dns):
    import features.minecraft as feature

    hosts = []

    async def stats(*, host, **_):
        hosts.append(host)
        return []

    monkeypatch.setattr(feature, "get_minecraft_stats_with_retry", stats)
    dns("10.0.0.4")
    settings = MinecraftSettings.from_config(
        {
            "minecraftSftpHost": "mc.lan",
            "minecraftSftpUsername": "u",
            "minecraftSftpPassword": "p",  # pragma: allowlist secret
            "minecraftSftpHostKey": "ssh-ed25519 AAAA",
        }
    )
    ext = StatsMixin()
    await ext._get_player_stats(LISTED, settings)
    assert hosts == ["mc.lan"]
    assert await ext._get_player_stats(OTHER, settings) == []  # logged, as a server down is
    assert hosts == ["mc.lan"]  # never contacted
    dns("1.1.1.1")
    await ext._get_player_stats(OTHER, settings)
    assert hosts == ["mc.lan", "1.1.1.1"]


async def test_satisfactory(dns):
    dns("10.0.0.4")
    assert await satisfactory.reachable_address(LISTED, "sf.lan:7777") == "sf.lan:7777"
    with pytest.raises(PrivateAddressError, match=SAYS):
        await satisfactory.reachable_address(OTHER, "sf.lan:7777")
    dns("2606:4700:4700::1111")
    assert (
        await satisfactory.reachable_address(OTHER, "sf.example:7777")
        == "[2606:4700:4700::1111]:7777"
    )


@pytest.mark.parametrize(
    ("module", "settings"),
    [
        ("moduleUptime", {"uptimeKumaUrl": "http://127.0.0.1:9", "uptimeKumaApiKey": "k"}),
        ("moduleMinecraft", {"minecraftIp": "127.0.0.1", "minecraftPort": "9"}),
        (
            "moduleSatisfactory",
            {
                "satisfactoryServerIp": "127.0.0.1",
                "satisfactoryServerPort": "9",
                "satisfactoryServerToken": "t",
                "satisfactoryServerCertificateSha256": "ab" * 32,
            },
        ),
    ],
)
async def test_the_dashboards_check_says_the_address_is_private(module, settings):
    def endpoint(guild):
        router = checks.create_router(FakeWebUI.with_server(guild, {module: settings}))
        return next(r for r in router.routes if r.path.endswith("/check")).endpoint

    with pytest.raises(HTTPException) as refused:
        await endpoint(OTHER)(None, OTHER, module)
    assert refused.value.status_code == 422 and SAYS in refused.value.detail
    with pytest.raises(HTTPException) as down:  # tried, and nothing answers there
        await endpoint(LISTED)(None, LISTED, module)
    assert down.value.status_code == 502
    await http_client.close()


# ── A new client ────────────────────────────────────────────────────────────

# Who may use the shared session, which reaches the private network: each calls an
# address of the bot's (a constant or a global section), never one of a server's settings.
SHARED_SESSION = {
    "extensions/spotify/_embeds.py",
    "extensions/zevent/discord_event.py",
    "features/coloc/api_client.py",
    "src/core/http.py",
    "src/integrations/twitch_auth.py",
    "src/integrations/uptime_kuma.py",  # push_heartbeat: the global section
    "src/integrations/youtube_playlists.py",
    "src/webui/auth.py",
}


def test_a_servers_address_never_goes_through_the_shared_session():
    users = set()
    for folder in ("src", "features", "extensions"):
        for path in (ROOT / folder).rglob("*.py"):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if (
                    isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Attribute)
                    and node.func.attr == "session"
                    and ast.unparse(node.func.value).endswith("http_client")
                ):
                    users.add(path.relative_to(ROOT).as_posix())
    assert users == SHARED_SESSION, (
        "an address of a server's settings goes through guild_request() (or connect_host() for "
        "a socket); a new caller of the bot's own address is added to SHARED_SESSION"
    )
