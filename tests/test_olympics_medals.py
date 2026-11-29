"""The Olympics medal table read from a recorded payload (``tests/data/olympics``), P48."""

import json
from pathlib import Path

import pytest

from features.olympics import medals

PAYLOAD = json.loads((Path(__file__).parent / "data/olympics/medals.json").read_text("utf-8"))
EMOJIS = {"ME_GOLD": "🥇", "ME_SILVER": "🥈", "ME_BRONZE": "🥉"}


@pytest.fixture
def table():
    return medals.standings(PAYLOAD)


def test_the_table_in_rank_order(table):
    assert [c["organisation"] for c in table] == ["NOR", "ITA", "FRA"]
    assert medals.standings({}) == [] and medals.standings(None) == []


def test_a_countrys_medals_carry_their_discipline_and_leave_the_payload_alone(table):
    france = medals.country_standing(table, "FRA")
    won = medals.country_medals(france)
    assert [(m["disciplineName"], m["competitorCode"]) for m in won] == [
        ("Biathlon", "FRA01"),
        ("Biathlon", "F2"),
        ("Ski alpin", "F3"),
        ("Ski alpin", "F4"),
    ]
    assert "disciplineName" not in france["disciplines"][0]["medalWinners"][0]
    assert medals.country_medals(None) == [] and medals.country_standing(table, "USA") is None


def test_a_medal_is_told_apart_by_its_event_colour_and_winner():
    gold = {"eventCode": "BTH", "medalType": "ME_GOLD", "competitorCode": "F2"}
    assert medals.medal_key(gold) == "BTH_ME_GOLD_F2"
    assert medals.medal_key({}) == "__"


def test_totals_are_the_total_row(table):
    assert medals.totals(table[0]) == {"gold": 5, "silver": 3, "bronze": 2, "total": 10}
    assert medals.totals(None) == {"gold": 0, "silver": 0, "bronze": 0, "total": 0}
    counts = medals.totals(table[2])
    assert medals.totals_text(counts) == "🥇 2 | 🥈 1 | 🥉 1 | **Total : 4**"
    assert medals.totals_text(counts, bold_total=False).endswith("| Total : 4")


def test_gold_first_then_by_date(table):
    ordered = medals.by_colour(medals.country_medals(medals.country_standing(table, "FRA")))
    assert [(m["medalType"], m["date"]) for m in ordered] == [
        ("ME_GOLD", "2026-02-10"),
        ("ME_GOLD", "2026-02-15"),
        ("ME_SILVER", "2026-02-07"),
        ("ME_BRONZE", "2026-02-17"),
    ]


def test_a_medal_as_a_field(table):
    relay, sprint, *_ = medals.country_medals(medals.country_standing(table, "FRA"))
    assert medals.medal_line(sprint, EMOJIS, who="France", team="Équipe de France") == (
        "🥇 Biathlon — Sprint 7,5 km femmes",
        "SIMON Julia • 10/02",
    )
    assert medals.medal_line(relay, EMOJIS, who="France", team="Équipe de France")[1] == (
        "Équipe de France • 17/02"
    )
    assert (
        medals.short_date("demain") == "demain" and medals.long_date("2026-02-10") == "10/02/2026"
    )
    assert medals.rank_text(1) == "1er" and medals.rank_text(3) == "3e"


def test_the_table_text_marks_the_followed_country(table):
    text = medals.standings_table(table, 2, highlight="FRA", flag=lambda code: f"[{code}]")
    lines = text.splitlines()
    assert lines[0] == lines[-1] == "```" and len(lines) == 6  # fence, header, rule, 2 rows, fence
    assert lines[3].startswith(" 1 [NOR] Norvège") and lines[3].endswith("  10")
    assert "◄" not in text  # France is 3rd: not in the top 2
    assert medals.standings_table(table, 3, highlight="FRA", flag=str).splitlines()[5].endswith("◄")


# ── The embeds and /jo pays, from the same payload ─────────────────────


@pytest.fixture
def olympics(store_config):
    from discord_fakes import bare_extension

    from extensions.olympics import OlympicsExtension

    store_config({"servers": {"1": {"moduleOlympics": {"enabled": True}}}})

    async def fetch(path, retries=3):
        return PAYLOAD

    return bare_extension(OlympicsExtension, None, _olympics_fetch=fetch)


async def test_the_standings_embed_adds_france_below_the_top(olympics):
    table = await olympics._fetch_medal_standings()
    embed = olympics._build_standings_embed(table, top_n=2)
    assert "Norvège" in embed.description and "France" not in embed.description
    assert [f.name for f in embed.fields] == ["🇫🇷 France (#3)"]
    assert olympics._build_standings_embed(table, top_n=3).fields == []


async def test_frances_medals_and_the_alert(olympics):
    won = await olympics._fetch_france_medals()
    standing = olympics._get_country_standing(await olympics._fetch_medal_standings(), "FRA")
    embed = olympics._build_france_medals_embed(won, standing)
    assert [f.name.split()[0] for f in embed.fields] == ["🥇", "🥇", "🥈", "🥉", "📊"]
    assert embed.fields[-1].value.endswith("(#3)")
    alert = olympics._build_medal_alert_embed(won[1], standing, logo_url="https://ex/logo.png")
    assert "SIMON Julia" in alert.description and "10/02/2026" in alert.description
    assert [f.name for f in alert.fields] == ["🇫🇷 Bilan France", "📊 Classement"]
    assert "**3e**" in alert.fields[1].value
    empty = olympics._build_france_medals_embed([], standing)
    assert empty.description == "Aucune médaille pour le moment." and empty.fields == []


async def test_jo_pays_shows_a_country_or_says_which_code_to_type(olympics):
    from discord_fakes import FakeCtx, run

    from extensions.olympics import OlympicsExtension

    ctx = FakeCtx(guild_id=1)
    await run(OlympicsExtension.cmd_pays, olympics, ctx, code=" ita ")
    [embed] = ctx.replies[0]["embeds"]
    assert "Italie" in embed.title and embed.description == "Aucune médaille pour le moment."
    assert embed.fields[-1].value.endswith("(#2)")
    unknown = FakeCtx(guild_id=1)
    await run(OlympicsExtension.cmd_pays, olympics, unknown, code="xyz")
    assert "XYZ" in str(unknown.replies[0]) and "FRA" in str(unknown.replies[0])
