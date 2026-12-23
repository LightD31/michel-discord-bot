"""Every collection says what becomes of the member ids it holds (P53).

``/mes-donnees`` missed nine fields because nothing listed the collections it had
to know. A collection the code names must be in ``features/userdata/stores.py``,
where each field holding a member id says whether it is deleted, anonymised or kept.
"""

import ast
import re

from source_scan import parse, python_files, rel

from features.userdata.repository import _AUTHOR_FIELDS, _VOTE_MAPS
from features.userdata.stores import STORES
from features.userdata.summary import KEPT_REASONS

# The calls that take a collection's name, and which argument it is.
ACCESSORS = {"_col": -1, "get_guild_collection": -1, "get_global_collection": -1, "next_number": 0}
DATABASE = re.compile(r"(^|\W|_)(?<!by_)db(\(.*\))?$")  # not ``stats_by_db``
# Functions taking the collection from their caller, which names it.
PASSED_ON = {
    ("src/core/db.py", "name or self.COLLECTION"),
    ("src/core/db.py", "collection"),
    ("src/core/db.py", "col_name"),  # the backup, which walks every collection
    ("features/coloc/storage.py", "name"),
    ("features/achievements/repository.py", "collection"),
    ("features/userdata/repository.py", "name"),
    ("features/spotify/repository.py", "name"),
}


def _string(node: ast.expr, constants: dict[str, str]) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr) and isinstance(node.values[0], ast.Constant):
        return f"{node.values[0].value}*"  # one collection per streamer, say
    name = ast.unparse(node).rpartition(".")[2]
    return constants.get(name)


def _constants(tree: ast.Module) -> dict[str, str]:
    return {
        ast.unparse(target): node.value.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Assign)
        and isinstance(node.value, ast.Constant)
        and isinstance(node.value.value, str)
        for target in node.targets
    }


def _own_collections(tree: ast.Module, constants: dict[str, str]) -> list[str]:
    """The ``COLLECTION`` of a file's repositories (a file can hold several)."""
    return [
        name
        for node in ast.walk(tree)
        if isinstance(node, ast.Assign)
        and [ast.unparse(target) for target in node.targets] == ["COLLECTION"]
        and (name := _string(node.value, constants))
    ]


def named_collections() -> tuple[dict[str, str], set[tuple[str, str]]]:
    """``({collection: a file naming it}, {(file, expression) not resolved})``."""
    found: dict[str, str] = {}
    unknown: set[tuple[str, str]] = set()
    for path in python_files("src", "features", "extensions"):
        tree = parse(path)[0]
        constants = _constants(tree)
        for node in ast.walk(tree):
            target: ast.expr | None = None
            if isinstance(node, ast.Call) and node.args:
                accessor = ast.unparse(node.func).rpartition(".")[2]
                if accessor in ACCESSORS:
                    target = node.args[ACCESSORS[accessor]]
            elif isinstance(node, ast.Subscript) and DATABASE.search(ast.unparse(node.value)):
                target = node.slice
            if target is None:
                continue
            name = _string(target, constants)
            if name is None:
                unknown.add((rel(path), ast.unparse(target)))
            else:
                found.setdefault(name, rel(path))
        for name in _own_collections(tree, constants):
            found.setdefault(name, rel(path))
    return found, unknown


def test_every_collection_says_what_becomes_of_a_member():
    found, unknown = named_collections()
    assert len(found) > 40  # the scan still reads the code
    undeclared = {name: where for name, where in found.items() if name not in STORES}
    assert not undeclared, "to declare in features/userdata/stores.py"
    assert unknown <= PASSED_ON, "a collection named in a way this test doesn't read"


def test_a_collection_nobody_declared_is_caught(tmp_path):
    source = 'EVENTS = "new_events"\nclass R:\n    def f(self):\n        self._col(EVENTS)\n'
    tree = ast.parse(source)
    call = next(n for n in ast.walk(tree) if isinstance(n, ast.Call))
    assert _string(call.args[-1], _constants(tree)) == "new_events"
    assert "new_events" not in STORES


def test_the_table_and_the_deletion_agree():
    for name, field, *_ in _AUTHOR_FIELDS:
        assert STORES[name][field] == "anonymised", (name, field)
    for name in _VOTE_MAPS:
        assert STORES[name]["votes.*"] == "anonymised", name


def test_what_is_kept_has_its_reason():
    """The answer to ``/mes-donnees supprimer`` names it in words, not as a collection."""
    bots_own = {
        "member_purges",
        "spotify_vote_cooldowns",
        "dashboard_audit",
        "webui_sessions",
        "config_history",
        "secret_santa_banned_pairs",  # goes with the draw it shaped
    }
    kept = {name for name, fields in STORES.items() if any("kept" in f for f in fields.values())}
    assert kept - bots_own <= set(KEPT_REASONS)
