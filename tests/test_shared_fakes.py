"""A test file uses the shared fakes rather than copy them (P39, P50).

The Discord fakes live in ``discord_fakes.py``, the dashboard's in
``webui_fakes.py``, and a feature's in-memory repository in its own
``<feature>_fakes.py``. A test whose fake does something special subclasses
the shared one under a name of its own (``SlotBot``, ``EventsGuild``), so a
class named like a shared fake in a test file is a copy that drifted away.
"""

import ast
from pathlib import Path

TESTS = Path(__file__).parent


def shared_fakes() -> dict[str, str]:
    """Every public class of a ``*_fakes.py`` module, by name: the module."""
    found: dict[str, str] = {}
    for path in sorted(TESTS.glob("*_fakes.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in tree.body:
            if isinstance(node, ast.ClassDef) and not node.name.startswith("_"):
                found[node.name] = path.name
    return found


def test_no_test_file_redefines_a_shared_fake():
    shared = shared_fakes()
    copies = [
        f"{path.name}:{node.lineno} defines {node.name} (shared in {shared[node.name]})"
        for path in sorted(TESTS.glob("test_*.py"))
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
        if isinstance(node, ast.ClassDef) and node.name in shared
    ]
    assert not copies, "\n".join(copies)


def test_the_scan_knows_the_shared_fakes():
    shared = shared_fakes()
    assert {"FakeBot", "FakeChannel", "FakeCtx", "FakeGuild", "FakeMember"} <= set(shared)
    assert {"FakeWebUI", "MemoryXp", "MemoryTricount"} <= set(shared)
