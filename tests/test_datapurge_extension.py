"""The purge schedule follows the guilds the bot is in (O01)."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

import extensions.datapurge as datapurge


class Repo:
    def __init__(self):
        self.pending: dict[str, datetime] = {}
        self.purged: list[str] = []

    async def schedule(self, guild_id, left_at):
        self.pending.setdefault(guild_id, left_at)

    async def cancel(self, guild_ids):
        found = [g for g in guild_ids if g in self.pending]
        for g in found:
            del self.pending[g]
        return len(found)

    async def due(self, now):
        return [g for g, at in self.pending.items() if at + timedelta(days=30) <= now]

    async def purge(self, guild_id):
        self.purged.append(guild_id)
        self.pending.pop(guild_id, None)


class Idle:
    running = True


class Departures:
    cancelled: list[str] = []

    async def cancel_guild(self, guild_id):
        Departures.cancelled.append(guild_id)
        return 0


@pytest.fixture
def ext(monkeypatch, store_config, tmp_path):
    for service in datapurge.ACCOUNTS:
        monkeypatch.setattr(service, "TOKEN_DIR", tmp_path / service.__name__)
        service.TOKEN_DIR.mkdir()
    store_config({"servers": {"1": {"moduleXp": {}}, "2": {"moduleXp": {}}}})
    monkeypatch.setattr(datapurge.mongo_manager, "guild_ids_with_data", _stored(["1", "2", "3"]))
    monkeypatch.setattr(datapurge.config_store, "mutate", _mutate)
    monkeypatch.setattr(datapurge, "DeparturesRepository", Departures)
    Departures.cancelled = []
    ext = object.__new__(datapurge.DataPurgeExtension)
    ext.bot = SimpleNamespace(user=SimpleNamespace(_guild_ids={1}))
    ext.repo = Repo()
    ext.purge_left_guilds = Idle()
    return ext


def _stored(ids):
    async def guild_ids_with_data():
        return list(ids)

    return guild_ids_with_data


def _mutate(mutator):
    from src.core.config import config_store

    mutator(config_store._data)
    return config_store._data


async def test_guilds_left_while_offline_are_scheduled(ext):
    ext.repo.pending["1"] = datetime(2026, 1, 1, tzinfo=UTC)  # left once, then back
    await datapurge.DataPurgeExtension.on_startup.callback(ext)
    assert set(ext.repo.pending) == {"2", "3"}


async def test_due_guilds_lose_their_data_and_settings(ext, monkeypatch):
    from src.core.config import config_store

    long_ago = datetime(2026, 1, 1, tzinfo=UTC)
    ext.repo.pending = {"1": long_ago, "2": long_ago}
    await datapurge.DataPurgeExtension.purge_left_guilds.callback(ext)

    assert ext.repo.purged == ["2"]  # guild 1 is back: kept
    assert "2" not in config_store._data["servers"] and "1" in config_store._data["servers"]
    assert ext.repo.pending == {}
    assert Departures.cancelled == ["2"]  # its departures go with its database


async def test_leaving_and_rejoining(ext):
    await datapurge.DataPurgeExtension.on_guild_left.callback(ext, SimpleNamespace(guild_id=5))
    assert "5" in ext.repo.pending
    await datapurge.DataPurgeExtension.on_guild_join.callback(ext, SimpleNamespace(guild_id=5))
    assert "5" not in ext.repo.pending


def _connect(*guild_ids):
    for service in datapurge.ACCOUNTS:
        for guild_id in guild_ids:
            service.token_path(guild_id).write_text("{}", encoding="utf-8")


async def test_due_guilds_lose_their_spotify_and_youtube_logins(ext):
    _connect("1", "2")
    long_ago = datetime(2026, 1, 1, tzinfo=UTC)
    ext.repo.pending = {"1": long_ago, "2": long_ago}
    await datapurge.DataPurgeExtension.purge_left_guilds.callback(ext)

    for service in datapurge.ACCOUNTS:
        assert service.token_path("1").exists()  # guild 1 is back: kept
        assert not service.token_path("2").exists()


async def test_a_login_left_behind_by_an_earlier_purge_is_scheduled(ext):
    """Guild 4 has no database any more, only the file older versions forgot."""
    _connect("1", "4")
    (datapurge.ACCOUNTS[0].TOKEN_DIR / "notes.json").write_text("{}", encoding="utf-8")
    await datapurge.DataPurgeExtension.on_startup.callback(ext)
    assert set(ext.repo.pending) == {"2", "3", "4"}


async def test_a_login_that_cannot_be_deleted_keeps_the_purge_pending(ext, monkeypatch):
    def refuse(_guild_id):
        raise PermissionError("read-only")

    monkeypatch.setattr(datapurge, "forget_logins", refuse)
    ext.repo.pending = {"2": datetime(2026, 1, 1, tzinfo=UTC)}
    await datapurge.DataPurgeExtension.purge_left_guilds.callback(ext)
    assert "2" in ext.repo.pending and ext.repo.purged == []


async def test_a_guild_that_fails_doesnt_keep_the_next_ones_data(ext, monkeypatch, caplog):
    def refuse_the_first(guild_id):
        if guild_id == "2":
            raise PermissionError("read-only")

    monkeypatch.setattr(datapurge, "forget_logins", refuse_the_first)
    long_ago = datetime(2026, 1, 1, tzinfo=UTC)
    ext.repo.pending = {"2": long_ago, "3": long_ago}
    await datapurge.DataPurgeExtension.purge_left_guilds.callback(ext)
    assert ext.repo.purged == ["3"] and set(ext.repo.pending) == {"2"}
