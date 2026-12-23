"""The logins the bot keeps on disk are written in one place, whole and private (P56)."""

import json
import os
import stat

import pytest

from src.core import backup_format
from src.core.backup_format import write_private_json


def test_a_file_is_replaced_whole_and_readable_by_the_bot_alone(tmp_path):
    path = tmp_path / "logins" / "1.json"
    write_private_json(path, {"token": "a"})
    write_private_json(path, {"token": "b"})
    assert json.loads(path.read_text()) == {"token": "b"}
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
    assert os.listdir(path.parent) == ["1.json"]


def test_two_writers_at_once_dont_share_a_temporary_file(tmp_path, monkeypatch):
    path = tmp_path / "1.json"
    replace, written = os.replace, []

    def interrupted(tmp, target):
        written.append(tmp)
        if len(written) == 1:  # the other writer comes in before the first one is done
            write_private_json(path, {"token": "second"})
        replace(tmp, target)

    monkeypatch.setattr(backup_format.os, "replace", interrupted)
    write_private_json(path, {"token": "first"})
    assert len(set(written)) == 2 and json.loads(path.read_text()) == {"token": "first"}


def test_a_failed_write_keeps_the_file_and_leaves_no_token_behind(tmp_path):
    path = tmp_path / "1.json"
    write_private_json(path, {"token": "a"})
    with pytest.raises(TypeError):
        write_private_json(path, {"token": object()})
    assert json.loads(path.read_text()) == {"token": "a"}
    assert os.listdir(tmp_path) == ["1.json"]
