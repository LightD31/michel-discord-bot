"""Generate ``config.example.json`` from the Web UI schema registry.

``config/`` is gitignored, so the config shape only exists in code — this
script materializes it. Every extension is imported so its
``@register_module`` / ``@register_section`` schemas land in the registry,
then a skeleton is emitted: declared defaults where available, otherwise an
empty value matching the field type.

An extension that fails to import is a hard error: its schema would be absent
from the registry and the emitted example would quietly lack that module's
section. Several extensions read ``config/config.json`` at import time, so run
this with a config in place (``config.example.json`` copied over is enough).

Usage::

    python scripts/generate_config_example.py            # writes config.example.json
    python scripts/generate_config_example.py --stdout   # prints instead
"""

from __future__ import annotations

import importlib
import json
import os
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

OUTPUT = Path(__file__).resolve().parent.parent / "config.example.json"

# Extensions tied to a dated event (or a single server's game) that ship off:
# main.py loads every other extension unless config.extensions says otherwise.
DISABLED_BY_DEFAULT = ("minecraft", "olympics", "speedons", "zevent")

# Empty value per widget type when the schema declares no default.
_TYPE_PLACEHOLDERS: dict[str, Any] = {
    "string": "",
    "secret": "",
    "url": "",
    "channel": "",
    "role": "",
    "member": "",
    "message": "",
    "number": 0,
    "boolean": False,
    "list": [],
    "channellist": [],
    "rolelist": [],
    "accountlist": [],
    "guildlist": [],
    "list:number": [],
    "messagelist": [],
    "embedlist": [],
    "commandlist": [],
    "teams": [],
    "uptimealerts": [],
    "models": [],
    "dict": {},
    "keyvaluemap": {},
    "spotifymap": [],
    "streamermap": {},
    "youtubechannelmap": {},
    "rssfeedmap": {},
    "discord2name": {},
}


def _import_extensions() -> list[str]:
    """Import every extension entry so schemas register; return the failures."""
    failures: list[str] = []
    for entry in sorted(os.listdir("extensions")):
        if entry.startswith("__"):
            continue
        if entry.endswith(".py"):
            module = f"extensions.{entry[:-3]}"
        elif os.path.isfile(os.path.join("extensions", entry, "__init__.py")):
            module = f"extensions.{entry}"
        else:
            continue
        try:
            importlib.import_module(module)
        except Exception as e:  # noqa: BLE001 — a broken extension must not block the rest
            failures.append(f"{module}: {e}")
    return failures


def _field_value(meta: dict[str, Any]) -> Any:
    # A URL's default stays in the code: written here, it would be copied into a
    # config and no longer follow the default when the service moves.
    if "default" in meta and meta.get("type") != "url":
        return meta["default"]
    return _TYPE_PLACEHOLDERS.get(meta.get("type", "string"), "")


def _skeleton_from_fields(fields: dict[str, dict[str, Any]]) -> dict[str, Any]:
    return {name: _field_value(meta) for name, meta in fields.items() if not meta.get("hidden")}


def _extension_toggles() -> dict[str, bool]:
    """``config.extensions``: the extensions that ship disabled (read by main.py)."""
    toggles = {}
    for name in DISABLED_BY_DEFAULT:
        if not (Path("extensions", f"{name}.py").exists() or Path("extensions", name).is_dir()):
            raise SystemExit(f"DISABLED_BY_DEFAULT names a missing extension: {name}")
        toggles[f"extensions.{name}"] = False
    return toggles


def build_example() -> dict[str, Any]:
    failures = _import_extensions()
    if failures:
        # An extension that fails to import never registers its schema, so the
        # generated example would silently lose that module's section. Refuse
        # to write a truncated example rather than hand operators a config
        # skeleton that is missing keys the bot expects.
        for failure in failures:
            print(f"error: could not import {failure}", file=sys.stderr)
        raise SystemExit(
            f"{len(failures)} extension(s) failed to import — "
            "config.example.json would be missing their sections."
        )

    from src.webui import schemas as schemas_module

    global_sections = {
        key: _skeleton_from_fields(schema.get("fields", {}))
        for key, schema in sorted(schemas_module.GLOBAL_CONFIG_SCHEMAS.items())
    }
    global_sections["extensions"] = _extension_toggles()

    modules: dict[str, Any] = {}
    for key, schema in sorted(schemas_module.MODULE_SCHEMAS.items()):
        if schema.get("directValue"):
            modules[key] = {}
            continue
        skeleton = _skeleton_from_fields(schema.get("fields", {}))
        skeleton.setdefault("enabled", False)
        modules[key] = skeleton

    return {
        "_readme": [
            "Skeleton generated by scripts/generate_config_example.py — do not edit by hand.",
            "Copy to config/config.json, fill in the secrets, and replace YOUR_SERVER_ID",
            "with your guild id. Most settings are editable from the Web UI afterwards.",
        ],
        "config": global_sections,
        "servers": {"YOUR_SERVER_ID": modules},
    }


def main() -> None:
    example = build_example()
    payload = json.dumps(example, indent=4, ensure_ascii=False) + "\n"
    if "--stdout" in sys.argv:
        sys.stdout.write(payload)
        return
    OUTPUT.write_text(payload, encoding="utf-8")
    print(f"Wrote {OUTPUT.relative_to(Path.cwd())}")


if __name__ == "__main__":
    main()
