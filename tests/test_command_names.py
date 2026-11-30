"""Commands speak French (P6): ``/niveau``, ``/sondage``, ``/musique ajouter titre:``.

Every guild command, subcommand group, subcommand and option is named in
French, without accents, words joined by hyphens (``/mes-donnees``,
``/lever-exclusion``, ``depense-id:``; since P13 options too: the Python
argument keeps its ``_`` through ``argument_name``).
English names are only for the commands anyone may install, which carry a
French localisation (``random_``, ``/ask``: ``src/discord_ext/locale.py``).

The check is a list of English words seen in commands, plus the shape of a
name; a new command named in English with a word not on the list gets past
it, so add the word.
"""

import json
import re
import subprocess
import sys

import pytest
from source_scan import ROOT

# English words that named a command, a group or an option before P6, and their kin.
ENGLISH = {
    "add",
    "after",
    "allow",
    "approve",
    "ban",
    "banpair",
    "before",
    "cancel",
    "channel",
    "check",
    "choices",
    "count",
    "create",
    "delete",
    "deny",
    "draw",
    "edit",
    "editpoll",
    "end",
    "endcharitycount",
    "entries",
    "faces",
    "feed",
    "feurstats",
    "finish",
    "id_",
    "implement",
    "info_",
    "kick",
    "leaderboard",
    "list",
    "listbans",
    "lock",
    "max",
    "menu_id",
    "name",
    "pair",
    "pin",
    "poll",
    "prize",
    "purge",
    "rank",
    "register",
    "remind",
    "reminder",
    "remove",
    "reroll",
    "reset",
    "reveal",
    "send",
    "sensor",
    "set",
    "setup",
    "slowmode",
    "song",
    "songinfo",
    "start",
    "status",
    "suggest",
    "sync",
    "test",
    "timeout",
    "timezone",
    "title",
    "unban",
    "unbanpair",
    "unlock",
    "untimeout",
    "user",
    "username",
    "view",
    "vote",
    "warn",
    "with",
    "addsong",
    "addwithvote",
    "rappelvote",
    "hideyear",
    "subgroups",
    "backup",
    "backups",
    "member",
    "separator",
}
NAME = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")

_PROBE = r"""
import importlib, inspect, json, os, sys

import src.core.config as config

config.CONFIG_PATH = "config.example.json"

from interactions import SlashCommand

found = []
for entry in sorted(os.listdir("extensions")):
    name = entry.removesuffix(".py")
    if name.startswith("_") or name == "__pycache__":
        continue
    module = importlib.import_module("extensions." + name)
    for cls in vars(module).values():
        if not inspect.isclass(cls):
            continue
        for klass in cls.__mro__:
            for obj in vars(klass).values():
                if not isinstance(obj, SlashCommand):
                    continue
                localised = bool(getattr(obj.name, "french", None))
                found.append({
                    "extension": name,
                    "path": [str(p) for p in (obj.name, obj.group_name, obj.sub_cmd_name) if p],
                    "options": [str(o.name) for o in obj.options or []],
                    "option_details": [
                        {
                            "name": str(o.name),
                            "description": str(o.description),
                            "type": int(o.type),
                            "autocomplete": bool(getattr(o, "autocomplete", False)),
                        }
                        for o in obj.options or []
                    ],
                    "localised": localised,
                    "french": str(getattr(obj.name, "french", "") or ""),
                })
from src.webui import schemas
from src.webui.schemas import ModuleHelp

helps = {key: list(cls.__help__.commands) for key, cls in schemas._MODULE_REGISTRY.items()
         if cls.__help__ is not None}
missing = sorted(key for key, cls in schemas._MODULE_REGISTRY.items() if cls.__help__ is None)
for entry in sorted(os.listdir("extensions")):
    name = entry.removesuffix(".py")
    if name.startswith("_") or name == "__pycache__":
        continue
    for cls in vars(importlib.import_module("extensions." + name)).values():
        own = getattr(cls, "HELP", None) if inspect.isclass(cls) else None
        if isinstance(own, ModuleHelp):
            helps[f"extensions.{name}"] = list(own.commands)
descriptions = [
    str(field.get("description") or "")
    for registry in (schemas.MODULE_SCHEMAS, schemas.GLOBAL_CONFIG_SCHEMAS)
    for schema in registry.values()
    for field in (schema.get("fields") or {}).values()
]
with open(sys.argv[1], "w", encoding="utf-8") as f:
    json.dump(
        {"commands": found, "helps": helps, "without_help": missing, "descriptions": descriptions},
        f,
    )
"""


@pytest.fixture(scope="module")
def probe(tmp_path_factory) -> dict:
    target = tmp_path_factory.mktemp("names") / "commands.json"
    subprocess.run(
        [sys.executable, "-c", _PROBE, str(target)],
        cwd=ROOT,
        check=True,
        capture_output=True,
        timeout=120,
    )
    return json.loads(target.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def commands(probe) -> list[dict]:
    return probe["commands"]


def english_words(name: str) -> set[str]:
    return {w for w in re.split(r"[-_]", name) if w in ENGLISH} | ({name} & ENGLISH)


def offenders(commands: list[dict]) -> list[str]:
    found = []
    for command in commands:
        if command["localised"]:
            continue  # installable anywhere: English with a French localisation
        where = "/" + " ".join(command["path"])
        for part in command["path"]:
            if not NAME.match(part) or english_words(part):
                found.append(f"{where}: {part}")
        for option in command["options"]:
            if not NAME.match(option) or english_words(option):
                found.append(f"{where} {option}:")
    return sorted(set(found))


def test_commands_and_options_are_named_in_french(commands):
    assert commands, "the probe found no command"
    assert offenders(commands) == [], (
        "name commands and options in French, unaccented, words joined by hyphens; "
        "keep the Python name with argument_name=… (docs/conventions/discord-messages.md)"
    )


def test_every_module_explains_itself_in_aide(probe):
    """Each module's schema has a ``__help__``: /aide shows it when the module is picked."""
    assert probe["without_help"] == [], "give the schema a __help__ = ModuleHelp(…): /aide shows it"


def test_the_commands_aide_recommends_exist(probe, commands):
    """A ``__help__`` names commands as typed; a rename must not leave /aide pointing at nothing."""
    typed = {"/" + " ".join(c["path"]) for c in commands}
    wrong = {
        where: [c for c in listed if c not in typed]
        for where, listed in probe["helps"].items()
        if any(c not in typed for c in listed)
    }
    assert wrong == {}, "a __help__ names a command that does not exist: update it after a rename"
    assert all(len(listed) <= 3 for listed in probe["helps"].values())


def test_the_probe_sees_the_renamed_commands(commands):
    paths = {" ".join(c["path"]) for c in commands}
    assert {"niveau", "classement", "musique ajouter", "tricount bilan", "sondage"} <= paths


@pytest.mark.parametrize(
    ("path", "options"),
    [
        (["rank"], []),
        (["giveaway", "start"], ["prize"]),
        (["zevent_finish"], []),
        (["poll"], ["question", "options"]),
        (["sondage"], ["reset_reactions"]),
        (["anniversaire"], ["hideyear"]),
        (["sondage"], ["Question"]),
        (["concours", "liste"], ["channel"]),
        (["tricount", "supprimer-depense"], ["depense_id"]),
    ],
)
def test_english_or_misshapen_names_are_caught(path, options):
    command = {"path": path, "options": options, "localised": False}
    assert offenders([command]) != []


def test_a_french_command_passes():
    command = {
        "path": ["tricount", "recurrente", "ajouter"],
        "options": ["groupe", "montant", "depense-id"],
        "localised": False,
    }
    assert offenders([command]) == []


def test_a_localised_command_may_keep_its_english_name():
    assert offenders([{"path": ["pick"], "options": ["choices"], "localised": True}]) == []


# ── No id typed by hand (P7, P43) ─────────────────────────────────────

# Discord's own pickers: a user, a channel, a role, a user or role.
PICKER_TYPES = {6, 7, 8, 9}
ASKS_FOR_AN_ID = re.compile(r"(?i)(\bid\b|identifiant|-id$)")
# The options that may still take an id, and why.
TYPED_ID_ALLOWED = {
    # No autocomplete lists messages (decided on #280).
    ("effacer", "avant"),
    ("effacer", "apres"),
    # A link pasted from vlr.gg; its bare id is accepted too.
    ("vlr match", "lien"),
}


def typed_id_offenders(commands: list[dict]) -> list[str]:
    found = []
    for command in commands:
        path = " ".join(command["path"])
        for option in command.get("option_details", []):
            asks = ASKS_FOR_AN_ID.search(option["name"]) or ASKS_FOR_AN_ID.search(
                option["description"]
            )
            if not asks or option["type"] in PICKER_TYPES or option["autocomplete"]:
                continue
            if (path, option["name"]) not in TYPED_ID_ALLOWED:
                found.append(f"/{path} {option['name']}: « {option['description']} »")
    return sorted(found)


def test_no_option_asks_for_an_id_to_type(commands):
    """A member never types an id (discord-messages.md): a picker type, or an autocomplete."""
    assert typed_id_offenders(commands) == [], (
        "give the option an autocomplete (matching_choices) or a user/role/channel type"
    )


def test_an_option_asking_for_an_id_is_caught():
    command = {
        "path": ["menu-roles", "supprimer"],
        "option_details": [
            {"name": "menu", "description": "ID du menu", "type": 3, "autocomplete": False}
        ],
    }
    assert typed_id_offenders([command]) != []
    command["option_details"][0]["autocomplete"] = True
    assert typed_id_offenders([command]) == []
