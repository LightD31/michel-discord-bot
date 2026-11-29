"""Backups on the global page (P45): the list, and « Sauvegarder maintenant », for developers."""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from webui_fakes import DEVELOPER, FakeWebUI

import src.webui.routes.backups as routes
from src.core import backup_format


@pytest.fixture
def folder(tmp_path, store_config):
    store_config({"config": {"backup": {"backupDir": str(tmp_path), "maxBackups": 3}}})
    for name, docs in (("2026-11-27_04-00-00", 10), ("2026-11-28_04-00-00", 12)):
        backup = tmp_path / name
        backup.mkdir()
        (backup / "global").mkdir()
        (backup / "global" / "xp.jsonl.gz").write_bytes(b"x" * 2048)
        backup_format.write_manifest(backup, name, {"global": {"xp": docs}, "guild_1": {"a": 1}})
    (tmp_path / "2026-11-29_04-00-00.partial").mkdir()  # killed mid-way: not a backup
    (tmp_path / "notes").mkdir()  # not a backup either
    return tmp_path


def client(developer=True) -> TestClient:
    ctx = FakeWebUI(session=DEVELOPER, developer=developer)
    app = FastAPI()
    app.include_router(routes.create_router(ctx))
    return TestClient(app)


def test_the_complete_backups_newest_first(folder):
    data = client().get("/api/backups").json()
    assert data["keep"] == 3
    assert [b["name"] for b in data["backups"]] == ["2026-11-28_04-00-00", "2026-11-27_04-00-00"]
    newest = data["backups"][0]
    assert (newest["databases"], newest["documents"]) == (2, 13)
    assert newest["size"] >= 2048 and newest["at"].startswith("2026-11-28T04:00:00")


def test_a_backup_now_uses_the_configured_folder_and_retention(folder, monkeypatch):
    asked, audits = [], []

    async def backup_all(backup_dir, max_backups):
        asked.append((backup_dir, max_backups))
        return f"{backup_dir}/2026-11-29_12-00-00"

    async def record(guild_id, session, action, **kwargs):
        audits.append((guild_id, action, kwargs.get("target")))

    monkeypatch.setattr(routes.mongo_manager, "backup_all", backup_all)
    monkeypatch.setattr(routes.audit, "record", record)
    assert client().post("/api/backups/run").json() == {"name": "2026-11-29_12-00-00"}
    assert asked == [(str(folder), 3)]
    assert audits == [(None, "backup.run", "2026-11-29_12-00-00")]


def test_only_developers(folder):
    http = client(developer=False)
    assert http.get("/api/backups").status_code == 403
    assert http.post("/api/backups/run").status_code == 403


def test_no_folder_yet_is_an_empty_list(tmp_path, store_config):
    store_config({"config": {"backup": {"backupDir": str(tmp_path / "none")}}})
    assert client().get("/api/backups").json() == {
        "keep": backup_format.DEFAULT_MAX_BACKUPS,
        "backups": [],
    }
