"""The commands the docs name exist, in French or in English (P50).

``README.md``, ``Privacy.md``, ``ToS.md``, ``docs/`` and the schemas' field
descriptions (shown on the dashboard) name commands as members type them. A
rename used to leave them pointing at nothing (``/zunivers journa remove``,
``journa set``). In backticks, the whole command is checked, each of its
``\\|`` alternatives too, up to its options; in a description, its first word.
A path (``/api/push``, ``/metrics``) is told apart by what follows it or by
its leading word.
"""

import re

import pytest
from source_scan import ROOT
from test_command_names import commands, probe  # noqa: F401 — the shared probe fixtures

DOCS = [ROOT / "README.md", ROOT / "Privacy.md", ROOT / "ToS.md"] + sorted(
    p
    for p in (ROOT / "docs").rglob("*.md")
    # The plan records what was found, old names included; the PR notes too.
    if p.name != "CONSOLIDATION.md" and "pr" not in p.relative_to(ROOT / "docs").parts
)
# Not commands: URL paths and folders the docs name, the APIs' routes included.
PATHS = {"api", "metrics", "tmp", "models", "chat", "static", "health", "healthz", "me", "push"}
PATHS |= {"events", "team", "match", "terms", "privacy", "invite"}
# Not Michel's: the ZUnivers game's own commands, which the reminders tell members to type.
GAME = {"journa", "bonus", "im"}
# Registered only where a developer guild is configured (DEV_GUILD), which the probe has not.
DEV_ONLY = {"nextvote"}
IN_BACKTICKS = re.compile(r"`(/[^`]*)`")
WORD = re.compile(r"^[a-z][a-z0-9-]*$")


def known(commands) -> set[str]:  # noqa: F811
    """Every command path and its prefixes, each word in English and, localised, in French."""
    paths: set[str] = set(GAME | DEV_ONLY)
    for command in commands:
        names = [command["path"]]
        if command["french"]:
            names.append([command["french"], *command["path"][1:]])
        for path in names:
            for n in range(1, len(path) + 1):
                paths.add(" ".join(path[:n]))
    return paths


def commands_in(text: str) -> list[list[str]]:
    """The command paths written in backticks: ``/a b\\|c d [x]`` gives a b d and a c d."""
    found = []
    for span in IN_BACKTICKS.findall(text):
        if re.match(r"/[\w-]+/", span):
            continue  # a path
        words = []
        for token in span[1:].replace("\\|", "|").split():
            if not all(WORD.match(alt) for alt in token.split("|")):
                break  # an option, a value, a bracket: the command ended
            words.append(token.split("|"))
        if not words or words[0][0] in PATHS:
            continue
        paths = [[]]
        for alternatives in words:
            paths = [p + [alt] for p in paths for alt in alternatives]
        found.extend(paths)
    return found


def unknown(text: str, paths: set[str]) -> list[str]:
    return sorted({"/" + " ".join(p) for p in commands_in(text) if " ".join(p) not in paths})


def test_the_docs_name_commands_that_exist(commands):  # noqa: F811
    paths = known(commands)
    wrong = {
        str(doc.relative_to(ROOT)): found
        for doc in DOCS
        if (found := unknown(doc.read_text(encoding="utf-8"), paths))
    }
    assert wrong == {}, "a doc names a command that doesn't exist: fix it after a rename"


def test_the_homepage_names_commands_that_exist(commands):  # noqa: F811
    page = (ROOT / "src/webui/static/home.html").read_text(encoding="utf-8")
    written = re.findall(r"<code>(/[^<]+)</code>", page)
    assert written
    assert unknown(" ".join(f"`{c}`" for c in written), known(commands)) == []


def test_the_dashboard_descriptions_name_commands_that_exist(probe, commands):  # noqa: F811
    tops = {p for p in known(commands) if " " not in p}
    wrong = sorted(
        {
            f"/{word}"
            for text in probe["descriptions"]
            for word in re.findall(r"(?<![\w/:.])/([a-z][a-z0-9-]*)(?![/\w.])", text)
            if word not in tops and word not in PATHS
        }
    )
    assert wrong == []


@pytest.mark.parametrize(
    ("text", "found"),
    [
        ("`/zunivers journa activer\\|remove`", ["/zunivers journa remove"]),
        ("`/demander (/ask)`", []),
        ("`/tricount depense [groupe]`", []),
        ("`/api/push`, `/metrics`", []),
        ("`/zunivers ninja [membre]`", []),
    ],
)
def test_the_scan_reads_a_command_as_written(text, found):
    paths = {"zunivers", "zunivers journa", "zunivers journa activer", "demander", "tricount"}
    paths |= {"tricount depense", "zunivers ninja"}
    assert unknown(text, paths) == found
