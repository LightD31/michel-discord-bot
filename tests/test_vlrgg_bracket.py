"""The bracket drawn as an image, and the view picked from the team's own match.

Payloads are trimmed from the self-hosted VLR.gg API in November 2026:
``/v2/events/matches?event_id=3177`` (EMEA Kickoff Türkiye Qualifier, whose
playoffs stage holds two GSL groups and then a double elimination bracket, with
no standings) and ``/v2/event/3185?stage=swiss-stage`` (LATAM South, a Swiss
stage with standings).
"""

from io import BytesIO
from types import SimpleNamespace
from typing import Any

import pytest
from interactions import File, MessageFlags
from PIL import Image

import extensions.vlrgg.api as vlrgg_api
from extensions.vlrgg import VlrggExtension
from extensions.vlrgg import notifications as vlrgg_notifications
from extensions.vlrgg._common import BRACKET_FILE, ScheduleDisplay, TeamConfig, TeamState
from extensions.vlrgg.notifications import _bracket_payload
from features.vlrgg import BracketImage, client
from features.vlrgg.bracket_image import (
    MAX_MATCHES_PER_ROUND,
    bracket_image,
    drawable,
    fingerprint,
    render_bracket,
)
from features.vlrgg.competition import (
    BracketMatch,
    BracketRound,
    Competition,
    bracket_rounds,
    bracket_side,
    group_of,
    is_elimination,
    round_label,
    series_of,
)
from src.discord_ext.look import card

TR_EVENT = {
    "event_id": "3177",
    "url_path": "https://www.vlr.gg/event/3177/vct-2027-emea-kickoff-t-rkiye-qualifier",
}
LATAM_EVENT = {
    "event_id": "3185",
    "url_path": "https://www.vlr.gg/event/3185/vct-2027-america-kickoff-latam-south-qualifier-playoffs",
}


def _match(
    match_id: str,
    stage: str,
    series: str,
    teams: tuple[str, str],
    score: tuple[str, str] = ("–", "–"),
    status: str = "Upcoming",
) -> dict[str, Any]:
    won = (score[0] > score[1], score[1] > score[0]) if status == "Completed" else (False, False)
    return {
        "match_id": match_id,
        "url": f"https://www.vlr.gg/{match_id}/x",
        "status": status,
        "stage": stage,
        "event_series": series,
        "team1": {"name": teams[0], "score": score[0], "is_winner": won[0]},
        "team2": {"name": teams[1], "score": score[1], "is_winner": won[1]},
    }


TR_PLAYOFFS = [
    _match(
        "793633",
        "Playoffs",
        "Opening (A)",
        ("Eternal Fire", "Misa Esports"),
        ("2", "0"),
        "Completed",
    ),
    _match(
        "793634",
        "Playoffs",
        "Opening (A)",
        ("Fire Flux Esports", "Trigon Titans"),
        ("0", "2"),
        "Completed",
    ),
    _match(
        "793638",
        "Playoffs",
        "Opening (B)",
        ("PCIFIC Esports", "team apanthe"),
        ("2", "0"),
        "Completed",
    ),
    _match(
        "793639",
        "Playoffs",
        "Opening (B)",
        ("Beşiktaş Esports", "Galatasaray Esports"),
        ("1", "2"),
        "Completed",
    ),
    _match(
        "793635",
        "Playoffs",
        "Winner's (A)",
        ("Eternal Fire", "Trigon Titans"),
        ("2", "0"),
        "Completed",
    ),
    _match(
        "793640",
        "Playoffs",
        "Winner's (B)",
        ("PCIFIC Esports", "Galatasaray Esports"),
        ("0", "2"),
        "Completed",
    ),
    _match(
        "793636",
        "Playoffs",
        "Elimination (A)",
        ("Misa Esports", "Fire Flux Esports"),
        ("1", "2"),
        "Completed",
    ),
    _match(
        "793641",
        "Playoffs",
        "Elimination (B)",
        ("team apanthe", "Beşiktaş Esports"),
        ("0", "2"),
        "Completed",
    ),
    _match("793637", "Playoffs", "Decider (A)", ("Trigon Titans", "Fire Flux Esports")),
    _match("793642", "Playoffs", "Decider (B)", ("PCIFIC Esports", "Beşiktaş Esports")),
    _match("794132", "Playoffs", "Upper Semifinals", ("TBD", "TBD")),
    _match("794133", "Playoffs", "Upper Semifinals", ("TBD", "TBD")),
    _match("794134", "Playoffs", "Upper Final", ("TBD", "TBD")),
    _match("794136", "Playoffs", "Lower Round 1", ("TBD", "TBD")),
    _match("794137", "Playoffs", "Lower Final", ("TBD", "TBD")),
    _match("794135", "Playoffs", "Grand Final", ("TBD", "TBD")),
]
SWISS = [
    _match(
        "790001", "Swiss Stage", "Round 1 (0-0)", ("EL LEGADO", "ARG.MIX"), ("2", "0"), "Completed"
    ),
    _match("790002", "Swiss Stage", "Round 2 (1-0)", ("EL LEGADO", "9z Globant")),
]
SWISS_STANDINGS = [
    {
        "stage": "Swiss Stage",
        "group": "",
        "columns": ["Team", "W", "L"],
        "rows": [
            {"Team": "EL LEGADO", "W": "1", "L": "0"},
            {"Team": "9z Globant", "W": "1", "L": "0"},
        ],
    }
]


# ── Rounds ───────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("series", "label"),
    [
        ("Opening (A)", "Matchs d'ouverture"),
        ("Winner's (B)", "Match des gagnants"),
        ("Elimination (A)", "Match d'élimination"),
        ("Decider (A)", "Match décisif"),
        ("Round of 16", "Huitièmes de finale"),
        ("Round of 128", "64es de finale"),
        ("Seed Decider", "Match de classement"),
        ("Upper Semifinals", "Demi-finales · Winner Bracket"),
    ],
)
def test_gsl_and_single_elimination_rounds_are_french(series: str, label: str) -> None:
    assert round_label(series) == label


def test_semifinals_stay_in_their_bracket_only_the_grand_final_is_apart() -> None:
    assert bracket_side("Semifinals") == bracket_side("Quarterfinals") == 0
    assert bracket_side("Upper Final") == 0
    assert bracket_side("Lower Final") == bracket_side("Decider (A)") == 1
    assert bracket_side("Grand Final") == 2


def test_a_group_round_names_its_group_a_swiss_round_none() -> None:
    assert group_of("Decider (B)") == "B"
    assert group_of("Round 2 (1-0)") == ""
    assert group_of("Upper Final") == ""


def test_the_team_s_group_is_shown_alone() -> None:
    rounds = bracket_rounds(TR_PLAYOFFS, "Playoffs", series_of("793637", TR_PLAYOFFS))

    assert [r.name for r in rounds] == [
        "Opening (A)",
        "Winner's (A)",
        "Elimination (A)",
        "Decider (A)",
    ]


def test_the_final_bracket_leaves_the_groups_out() -> None:
    rounds = bracket_rounds(TR_PLAYOFFS, "Playoffs", "Upper Final")

    assert [r.name for r in rounds] == [
        "Upper Semifinals",
        "Upper Final",
        "Lower Round 1",
        "Lower Final",
        "Grand Final",
    ]


def test_brackets_and_gsl_groups_are_eliminations_swiss_rounds_are_not() -> None:
    assert is_elimination(bracket_rounds(TR_PLAYOFFS, "Playoffs", "Opening (A)"))
    assert is_elimination(bracket_rounds(TR_PLAYOFFS, "Playoffs", "Grand Final"))
    assert is_elimination([BracketRound("Round of 16")])
    assert not is_elimination(bracket_rounds(SWISS, "Swiss Stage", "Round 2 (1-0)"))


# ── The view the team's match picks ──────────────────────────────────────────


def _fake_api(calls: list[tuple[str, dict[str, str]]]):
    async def fake_request(endpoint: str, params: dict[str, str] | None = None) -> dict:
        params = params or {}
        calls.append((endpoint, params))
        if endpoint == "v2/events":
            segments = [TR_EVENT, LATAM_EVENT] if params["q"] == "live" else []
        elif endpoint == "v2/events/matches":
            segments = TR_PLAYOFFS if params["event_id"] == "3177" else SWISS
        elif endpoint == "v2/event/3177":
            stages = [{"name": "Playoffs", "slug": "playoffs", "active": True}]
            segments = {"event": {"name": "Türkiye"}, "stages": stages, "standings": []}
        elif endpoint == "v2/event/3185":
            stages = [
                {"name": "Playoffs", "slug": "playoffs", "active": True},
                {"name": "Swiss Stage", "slug": "swiss-stage", "active": False},
            ]
            standings = SWISS_STANDINGS if params.get("stage") == "swiss-stage" else []
            segments = {"event": {"name": "LATAM"}, "stages": stages, "standings": standings}
        else:
            raise AssertionError(f"unexpected request {endpoint} {params}")
        return {"status": "success", "data": {"status": 200, "segments": segments}}

    return fake_request


@pytest.fixture(autouse=True)
def _fresh_caches():
    client._cache.clear()
    yield
    client._cache.clear()


def _next_match(match_id: str, url: str) -> dict[str, Any]:
    return {"upcoming": [{"match_id": match_id, "match_page": url}]}


async def test_auto_shows_the_bracket_of_the_team_s_gsl_group(monkeypatch) -> None:
    calls: list[tuple[str, dict[str, str]]] = []
    monkeypatch.setattr(client, "vlrgg_request", _fake_api(calls))
    url = (
        "https://www.vlr.gg/793637/trigon-titans-vs-fire-flux-esports-"
        "vct-2027-emea-kickoff-t-rkiye-qualifier-playoffs-decider-a"
    )

    competition = await client.fetch_team_competition(
        _next_match("793637", url), "auto", "Trigon Titans"
    )

    assert competition is not None
    assert (competition.view, competition.section) == ("bracket", "Groupe A")
    assert [r.name for r in competition.rounds][-1] == "Decider (A)"
    # An elimination round needs no standings: they are never asked.
    assert not any(p.get("stage") for _, p in calls)


async def test_auto_shows_the_standings_of_a_swiss_stage(monkeypatch) -> None:
    calls: list[tuple[str, dict[str, str]]] = []
    monkeypatch.setattr(client, "vlrgg_request", _fake_api(calls))
    url = (
        "https://www.vlr.gg/790002/el-legado-vs-9z-globant-"
        "vct-2027-america-kickoff-latam-south-qualifier-playoffs-swiss-stage-r2"
    )

    competition = await client.fetch_team_competition(
        _next_match("790002", url), "auto", "EL LEGADO"
    )

    assert competition is not None
    assert competition.view == "standings" and competition.section == ""
    assert [r.team for r in competition.tables[0].rows] == ["EL LEGADO", "9z Globant"]
    assert ("v2/event/3185", {"include": "event,stages,standings", "stage": "swiss-stage"}) in calls


async def test_forced_standings_of_a_gsl_group_fall_back_to_its_bracket(monkeypatch) -> None:
    monkeypatch.setattr(client, "vlrgg_request", _fake_api([]))
    url = (
        "https://www.vlr.gg/793642/pcific-esports-vs-be-ikta-esports-"
        "vct-2027-emea-kickoff-t-rkiye-qualifier-playoffs-decider-b"
    )

    competition = await client.fetch_team_competition(
        _next_match("793642", url), "standings", "PCIFIC Esports"
    )

    assert competition is not None
    assert (competition.view, competition.section) == ("bracket", "Groupe B")


# ── The image ────────────────────────────────────────────────────────────────


def _played(n: int, prefix: str = "T") -> list[BracketMatch]:
    return [
        BracketMatch(f"{prefix}{2 * i}", f"{prefix}{2 * i + 1}", "2", "0", 0, "Completed")
        for i in range(n)
    ]


def test_an_open_qualifier_loses_its_first_rounds_to_fit() -> None:
    rounds = [
        BracketRound("Round of 64", _played(32)),
        BracketRound("Round of 32", _played(16)),
        BracketRound("Round of 16", _played(8)),
        BracketRound("Round of 8", _played(4)),
    ]

    assert [r.name for r in drawable(rounds)] == ["Round of 16", "Round of 8"]


def test_no_image_when_a_round_still_does_not_fit() -> None:
    too_long = [
        BracketRound("Upper Final", _played(1)),
        BracketRound("Lower Round 1", _played(MAX_MATCHES_PER_ROUND + 1)),
    ]

    assert drawable(too_long) == []
    assert bracket_image(too_long) is None


def _yellow_pixels(image: Image.Image) -> int:
    """Pixels near the followed team's yellow (250, 200, 80), after downscaling."""
    return sum(
        count
        for count, (r, g, b) in image.getcolors(1 << 20) or []
        if r > 230 and 180 < g < 220 and b < 110
    )


def test_the_image_is_a_png_with_the_team_in_yellow() -> None:
    rounds = bracket_rounds(TR_PLAYOFFS, "Playoffs", "Decider (A)")

    with_team = Image.open(BytesIO(render_bracket(rounds, "Trigon Titans"))).convert("RGB")
    without = Image.open(BytesIO(render_bracket(rounds))).convert("RGB")

    assert with_team.size == without.size and with_team.width > with_team.height
    assert _yellow_pixels(with_team) > 50
    assert _yellow_pixels(without) == 0


def test_a_double_elimination_bracket_is_drawn() -> None:
    rounds = bracket_rounds(TR_PLAYOFFS, "Playoffs", "Grand Final")

    image = bracket_image(rounds)

    assert image is not None
    assert Image.open(BytesIO(image.png)).format == "PNG"


def test_the_fingerprint_moves_with_a_score() -> None:
    before = [BracketRound("Grand Final", [BracketMatch("A", "B", "0", "0", None, "LIVE")])]
    after = [BracketRound("Grand Final", [BracketMatch("A", "B", "1", "0", None, "LIVE")])]

    assert fingerprint(before, "A", "") == fingerprint(list(before), "A", "")
    assert fingerprint(before, "A", "") != fingerprint(after, "A", "")


# ── In the schedule ──────────────────────────────────────────────────────────


def _ext() -> VlrggExtension:
    ext = object.__new__(VlrggExtension)
    ext._brackets = {}
    return ext


def _playoffs() -> Competition:
    return Competition(
        "3177",
        "Türkiye",
        "Playoffs",
        rounds=bracket_rounds(TR_PLAYOFFS, "Playoffs", "Decider (A)"),
        section="Groupe A",
    )


def test_a_drawn_bracket_shows_the_image_not_the_rounds() -> None:
    embed = _ext()._build_competition_embed(_playoffs(), "Trigon Titans", drawn=True)

    assert embed is not None and not embed.fields
    assert embed.image is not None and embed.image.url == f"attachment://{BRACKET_FILE}"
    assert embed.description == "Playoffs · Groupe A · Arbre"


async def test_the_bracket_is_drawn_once_until_it_changes(monkeypatch) -> None:
    drawn: list[str] = []

    def fake_render(rounds: list[BracketRound], team: str = "", title: str = "") -> bytes:
        drawn.append(team)
        return b"png"

    monkeypatch.setattr(vlrgg_api, "render_bracket", fake_render)
    ext, tc = _ext(), TeamConfig("Trigon Titans")

    first = await ext._draw_bracket(tc, _playoffs(), "Trigon Titans")
    again = await ext._draw_bracket(tc, _playoffs(), "Trigon Titans")

    assert first is not None and again is first and drawn == ["Trigon Titans"]
    standings = Competition("1", "LATAM", "Swiss Stage", view="standings")
    assert await ext._draw_bracket(tc, standings, "Trigon Titans") is None


def _message(*names: str) -> SimpleNamespace:
    return SimpleNamespace(attachments=[SimpleNamespace(filename=n) for n in names])


def test_a_new_bracket_uploads_its_image() -> None:
    payload = _bracket_payload(_message(BRACKET_FILE), BracketImage(b"png", "new"), "old")

    assert isinstance(payload["file"], File) and payload["file"].file_name == BRACKET_FILE


def test_an_unchanged_bracket_already_shown_adds_nothing() -> None:
    assert _bracket_payload(_message(BRACKET_FILE), BracketImage(b"png", "same"), "same") == {}


def test_a_lost_image_is_uploaded_again() -> None:
    assert "file" in _bracket_payload(_message(), BracketImage(b"png", "same"), "same")


def test_a_bracket_no_longer_shown_takes_its_image_away() -> None:
    assert _bracket_payload(_message(BRACKET_FILE), None, "old") == {"attachments": []}
    assert _bracket_payload(_message(), None, "") == {}


async def test_the_schedule_sends_the_image_then_remembers_it(monkeypatch) -> None:
    edits: list[dict[str, Any]] = []
    message = _message()

    async def fake_edit(msg, **kwargs):
        edits.append(kwargs)

    async def shorten(embeds, guild_id, tags):
        return embeds

    async def fetch(tc, display):
        embed = card("moduleVlrgg", title="Türkiye")
        embed.set_image(url=f"attachment://{BRACKET_FILE}")
        return [embed], {}, None, BracketImage(b"png", "abc")

    async def resolved(*args, **kwargs):
        return message

    async def nothing(*args):
        return None

    monkeypatch.setattr(vlrgg_notifications, "edit_message_if_changed", fake_edit)
    monkeypatch.setattr(vlrgg_notifications, "shorten_embeds", shorten)
    monkeypatch.setattr(vlrgg_notifications, "fetch_or_create_persistent_message", resolved)
    ext = _ext()
    ext.bot = object()
    ext._fetch_team_schedule = fetch
    ext._handle_match_transitions = nothing
    team = TeamState(team_config=TeamConfig("Trigon Titans", channel_id="10"), server_id="1")

    await ext._update_team_schedule(team)

    (kwargs,) = edits
    assert kwargs["flags"] == MessageFlags.IS_COMPONENTS_V2
    assert kwargs["file"].file_name == BRACKET_FILE
    assert team.bracket_sent == "abc"


def test_auto_is_a_display_choice() -> None:
    assert ScheduleDisplay.from_config({"competitionView": "auto"}).competition == "auto"
