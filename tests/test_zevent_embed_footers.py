"""Embed footers credit exactly the sources that fed them, and the display
counts follow the guild's configuration.

Both optional data sources are configured per guild, so the credit has to
follow the configuration: naming a source the tracker never reached would be
a lie, and omitting one it leans on is what this file exists to prevent.
"""

from datetime import UTC, datetime, timedelta

import pytest

from extensions.zevent import embeds as module
from extensions.zevent._common import StreamerInfo
from extensions.zevent.api import ApiMixin
from extensions.zevent.embeds import (
    SOURCE_STATS,
    SOURCE_STREAMLABS,
    SOURCE_TWITCH,
    SOURCE_ZEVENT,
    EmbedsMixin,
    source_footer,
)
from features.zevent.models import DonationGoal, Participant, Show


class _Embeds(EmbedsMixin, ApiMixin):
    """EmbedsMixin with the two phase predicates its builders consult.

    ``ApiMixin`` only comes along for ``_safe_get_data``, which the
    top-donations builder reads the zevent.fr payload through.
    """

    _event_title = "ZEvent test"

    def _is_event_started(self) -> bool:
        return True

    def _is_main_event_started(self) -> bool:
        return True

    def goal_etas(self) -> dict[str, float]:
        return {}


@pytest.fixture(autouse=True)
def _configured(monkeypatch):
    """Both optional sources configured; individual tests switch them off."""
    monkeypatch.setattr(module, "STREAMLABS_API_URL", "https://streamlabscharity.test/team")
    monkeypatch.setattr(module, "STATS_API_URL", "https://stats.test")


def _roster() -> dict[str, StreamerInfo]:
    return {"Alice": StreamerInfo("Alice", "alice", True, "LAN", 0.0)}


def _location_embed(builder: _Embeds):
    return builder.create_location_embed(
        "streamers présents sur place", _roster(), withlink=False, total_count=1
    )


# ─── The helper ───────────────────────────────────────────────────────


def test_the_footer_lists_only_the_sources_given() -> None:
    assert source_footer("a", None, "b") == "Source : a / b ❤️"


def test_the_footer_is_empty_when_nothing_fed_the_embed() -> None:
    assert source_footer(None, None) == ""


# ─── Main embed ───────────────────────────────────────────────────────


def test_the_main_embed_credits_streamlabs_when_it_feeds_the_total() -> None:
    footer = _Embeds().create_main_embed("1 000 €").footer.text
    assert (
        footer
        == f"Michel·le · Zevent · Source : {SOURCE_ZEVENT} / {SOURCE_STREAMLABS} / {SOURCE_TWITCH} ❤️"
    )


def test_the_main_embed_drops_streamlabs_when_no_team_is_configured(monkeypatch) -> None:
    """Without a team URL the total is purely zevent.fr."""
    monkeypatch.setattr(module, "STREAMLABS_API_URL", "")
    footer = _Embeds().create_main_embed("1 000 €").footer.text
    assert SOURCE_STREAMLABS not in footer
    assert footer == f"Michel·le · Zevent · Source : {SOURCE_ZEVENT} / {SOURCE_TWITCH} ❤️"


# ─── Location embeds ──────────────────────────────────────────────────


def test_the_location_embed_credits_the_stats_site_for_the_split() -> None:
    """The LAN/remote split is the stats API's contribution, not zevent.fr's."""
    footer = _location_embed(_Embeds()).footer.text
    assert (
        footer
        == f"Michel·le · Zevent · Source : {SOURCE_ZEVENT} / {SOURCE_STATS} / {SOURCE_TWITCH} ❤️"
    )


def test_the_location_embed_drops_the_stats_site_when_unconfigured(monkeypatch) -> None:
    monkeypatch.setattr(module, "STATS_API_URL", "")
    footer = _location_embed(_Embeds()).footer.text
    assert SOURCE_STATS not in footer


# ─── Goals embed ──────────────────────────────────────────────────────


def test_the_goals_embed_credits_both_the_goals_and_the_pace(monkeypatch) -> None:
    """Goals come from the stats API; the pace ranking them is zevent.fr's."""
    monkeypatch.setattr(module, "GOALS_COUNT", 5)
    participants = [
        Participant(
            display_name="Alice",
            twitch_login="alice",
            twitch_id="1",
            location="LAN",
            raw_location="lan",
            live=True,
            amount_raised=500.0,
            next_goal=DonationGoal(name="Barbe", amount=1000.0),
        )
    ]
    embed = _Embeds().create_donation_goals_embed(participants)
    assert embed is not None
    assert embed.footer.text == f"Michel·le · Zevent · Source : {SOURCE_STATS} / {SOURCE_ZEVENT} ❤️"


# ─── Planning count ───────────────────────────────────────────────────


def _shows(count: int) -> list[Show]:
    start = datetime.now(UTC) + timedelta(hours=1)
    return [
        Show(
            name=f"Show {i}",
            description="",
            start=start + timedelta(hours=i),
            end=start + timedelta(hours=i, minutes=30),
            all_day=False,
        )
        for i in range(count)
    ]


def test_the_planning_shows_as_many_entries_as_configured(monkeypatch) -> None:
    monkeypatch.setattr(module, "PLANNING_COUNT", 3)
    embed = _Embeds().create_planning_embed(_shows(10))
    assert embed is not None
    assert len(embed.fields) == 3


def test_the_planning_embed_is_dropped_when_the_count_is_zero(monkeypatch) -> None:
    """Zero hides it entirely rather than rendering an empty embed."""
    monkeypatch.setattr(module, "PLANNING_COUNT", 0)
    assert _Embeds().create_planning_embed(_shows(10)) is None


def test_fewer_shows_than_configured_renders_them_all(monkeypatch) -> None:
    monkeypatch.setattr(module, "PLANNING_COUNT", 10)
    embed = _Embeds().create_planning_embed(_shows(2))
    assert embed is not None
    assert len(embed.fields) == 2


# ─── Top donations count ──────────────────────────────────────────────


def _streams(count: int) -> list[dict]:
    """zevent.fr ``live`` entries, richest first once sorted."""
    return [
        {
            "display": f"Streamer {i}",
            "twitch": f"streamer{i}",
            "donationAmount": {"number": 1000.0 - i, "formatted": f"{1000 - i} €"},
        }
        for i in range(count)
    ]


def test_the_top_donations_lists_as_many_streamers_as_configured(monkeypatch) -> None:
    monkeypatch.setattr(module, "TOP_DONATIONS_COUNT", 3)
    embed = _Embeds().create_top_donations_embed(_streams(10))
    assert embed is not None
    assert len(embed.fields[0].value.splitlines()) == 3


def test_the_top_donations_embed_is_dropped_when_the_count_is_zero(monkeypatch) -> None:
    """Zero hides it entirely rather than rendering an empty embed."""
    monkeypatch.setattr(module, "TOP_DONATIONS_COUNT", 0)
    assert _Embeds().create_top_donations_embed(_streams(10)) is None


def test_fewer_donating_streamers_than_configured_renders_them_all(monkeypatch) -> None:
    monkeypatch.setattr(module, "TOP_DONATIONS_COUNT", 10)
    embed = _Embeds().create_top_donations_embed(_streams(2))
    assert embed is not None
    assert len(embed.fields[0].value.splitlines()) == 2


def test_a_generous_top_donations_count_stays_within_the_field_limit(monkeypatch) -> None:
    """Entries are dropped whole rather than letting Discord reject the field."""
    monkeypatch.setattr(module, "TOP_DONATIONS_COUNT", 25)
    streams = _streams(25)
    for stream in streams:
        stream["display"] = stream["display"] + " " + "x" * 80
    embed = _Embeds().create_top_donations_embed(streams)
    assert embed is not None
    value = embed.fields[0].value
    assert len(value) <= 1024
    assert len(value.splitlines()) < 25


# ─── The logo (P43) ───────────────────────────────────────────────────


def test_the_logo_is_the_configured_url(monkeypatch) -> None:
    monkeypatch.setattr(module, "LOGO_URL", "https://cdn.test/zevent.png")
    assert _Embeds().create_main_embed("1 000 €").thumbnail.url == "https://cdn.test/zevent.png"


def test_no_logo_means_no_thumbnail(monkeypatch) -> None:
    monkeypatch.setattr(module, "LOGO_URL", "")
    assert _Embeds().create_main_embed("1 000 €").thumbnail is None
