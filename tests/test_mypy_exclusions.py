"""mypy checks every module: fix its errors, don't skip it in pyproject.toml."""

import tomllib

from source_scan import ROOT


def test_no_module_is_skipped():
    config = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    overrides = config["tool"]["mypy"].get("overrides", [])
    skipping = [o.get("module") for o in overrides if o.get("ignore_errors")]
    assert skipping == [], f"fix the errors instead of skipping: {skipping}"
