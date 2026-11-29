"""MDI's schedule and match text from a recorded bracket (``tests/data/mdi``), P48."""

import json
from pathlib import Path

import pytest

from features.mdi import bracket_matches, lines

PAYLOAD = json.loads((Path(__file__).parent / "data/mdi/bracket.json").read_text("utf-8"))


@pytest.fixture
def matches():
    return bracket_matches(PAYLOAD, "groupe-a")


def test_every_match_of_the_bracket_and_none_malformed(matches):
    # Upper, lower, the tiebreaker; the third-place entry has no id.
    assert [m.id for m in matches] == [101, 102, 103]
    assert {m.bracket_title for m in matches} == {"Groupe A"}
    assert bracket_matches({}, "x") == [] and bracket_matches(None, "x") == []


def test_the_phase_of_each_match(matches):
    done, live, waiting = matches
    assert [lines.match_phase(m) for m in matches] == ["terminal", "live", "scheduled"]
    assert lines.outcome_emoji(done, done.team_by_slug("echos")) == lines.STATUS_EMOJI_TERMINAL_WIN
    assert (
        lines.outcome_emoji(done, done.team_by_slug("liquid")) == lines.STATUS_EMOJI_TERMINAL_LOSS
    )
    assert lines.outcome_emoji(waiting, None) == lines.STATUS_EMOJI_TERMINAL_NEUTRAL
    assert [lines.position_label(m) for m in matches] == ["WB R1", "LB R2", "Tiebreaker"]


def test_a_schedule_line_from_the_followed_teams_side(matches):
    done, live, waiting = matches
    head, when = lines.schedule_line(done, done.team_by_slug("echos")).split("\n")
    assert head == "🏆 vs **Liquid** — `WB R1` — **2 – 1**"
    assert when.startswith("-# <t:") and when.endswith(":R>")
    assert lines.schedule_line(live, live.team_by_slug("echos")).startswith(
        "🔴 vs **Raiders** — `LB R2` — **0 – 0**"
    )
    assert lines.schedule_line(waiting, None) == "🟡 vs **TBD** — `Tiebreaker`"


def test_the_score_teams_and_watch_link(matches):
    done, live, waiting = matches
    assert lines.score_heading(done) == "## **Échos**  2 — 1  **Liquid**"
    assert lines.score_heading(waiting) == "## **TBD**  0 — 0  **TBD**"
    assert lines.team_line(done.first_team) == "#1 **Échos** (EU)"
    assert lines.watch_link(done) == "[YouTube](https://youtu.be/abc123)"
    assert lines.watch_link(live) == ""


def test_a_won_dungeon_with_its_splits(matches):
    done = matches[0]
    first = lines.game_line(done.games[0], done, done.team_by_slug("liquid"))
    header, teams, split1, split2 = first.split("\n")
    assert header == "❌ `G1` **Ara-Kara +20**"  # Liquid lost it
    assert teams == "**Échos** (0 💀) 22:25 vs Liquid (3 💀) 22:40"
    assert split1 == "-# ↳ S1  **10:05**  ·  10:40"
    assert split2 == "-# ↳ S2  12:20  ·  **12:00**"


def test_dungeons_under_way_and_to_come_and_the_skipped_left_out(matches):
    done, live, _ = matches
    under_way, to_come = lines.games_block(live, None).split("\n🟡")
    assert under_way.startswith("🔴 `G1` **Priory +20** *en cours*")
    assert "Raiders (1 💀) 9:58 vs Échos (0 💀) —" in under_way
    assert to_come == " `G2` **ROOK** *(à venir)*"
    assert "G4" not in lines.games_block(done, None)  # skipped


def test_long_fields_are_cut_between_lines():
    text = "\n".join(f"ligne {i:03d}" for i in range(300))
    chunks = lines.chunk_lines(text, limit=100)
    assert all(len(c) <= 100 for c in chunks) and "\n".join(chunks) == text
    assert lines.chunk_lines("court") == ["court"]
    assert lines.clock_time(None) == "—" and lines.clock_time(605) == "10:05"


def test_the_embeds_of_each_phase_and_the_schedule(matches, store_config):
    from extensions.mdi.embeds import EmbedsMixin

    store_config({"servers": {}})
    done, live, waiting = matches
    echos = done.team_by_slug("echos")
    builder = EmbedsMixin()
    won = builder._build_match_embed(done, echos, "https://raider.io/x", None)
    assert won.title.startswith("🏆") and "VICTOIRE" in won.description
    assert "Replay : [YouTube]" in won.description and won.fields[0].name == "Donjons"
    on_air = builder._build_match_embed(live, live.team_by_slug("echos"))
    assert on_air.title.startswith("🔴") and "En cours" in on_air.description
    coming = builder._build_match_embed(waiting, None)
    assert coming.title == "🟡 TBD vs TBD" and coming.fields == []
    schedule = builder._build_schedule_embed(echos, "echos", matches)
    assert [f.name for f in schedule.fields] == ["Groupe A"]
    assert schedule.fields[0].value.count("vs **") == 3
    empty = builder._build_schedule_embed(None, "echos", [])
    assert empty.title.startswith("📅 Echos") and empty.fields[0].name == "Aucun match"
