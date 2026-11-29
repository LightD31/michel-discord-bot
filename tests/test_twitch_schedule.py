"""A streamer's planning: which segments, and how each reads (P48)."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from features.twitch.schedule import LIVE_EMOJI, planned, segment_field

NOW = datetime(2026, 11, 29, 18, 0, tzinfo=UTC)


def segment(start_hours, length_hours=3, title="Soirée jeux", category="Just Chatting"):
    start = NOW + timedelta(hours=start_hours)
    return SimpleNamespace(
        title=title,
        category=SimpleNamespace(name=category) if category else None,
        start_time=start.replace(tzinfo=None),  # twitchAPI may hand naive UTC
        end_time=start + timedelta(hours=length_hours),
    )


def ts(moment, style):
    return f"<t:{int(moment.timestamp())}:{style}>"


def test_on_now_coming_and_past_the_horizon():
    on_now, tomorrow, far = segment(-1), segment(20), segment(24 * 11)
    assert planned([on_now, tomorrow, far], NOW) == [(on_now, True), (tomorrow, False)]


def test_a_live_segment_in_bold():
    name, value = segment_field(segment(-1), NOW, live=True)
    start = NOW - timedelta(hours=1)
    assert name == f"{LIVE_EMOJI} Soirée jeux"
    assert value == (
        f"**Just Chatting\nEn cours ({ts(start, 't')}-{ts(start + timedelta(hours=3), 't')})\n​**"
    )


def test_soon_is_relative_later_is_a_date():
    soon = segment(5)
    assert segment_field(soon, NOW, live=False)[1].startswith(
        f"Just Chatting\n{ts(NOW + timedelta(hours=5), 'R')} ("
    )
    later = segment(24 * 4)
    assert ts(NOW + timedelta(days=4), "D") in segment_field(later, NOW, live=False)[1]


def test_a_segment_without_title_or_category_or_end():
    bare = segment(5, title=None, category=None)
    bare.end_time = None
    name, value = segment_field(bare, NOW, live=False)
    assert name == "Pas de titre défini" and value.startswith("Pas de catégorie définie\n")
    start = ts(NOW + timedelta(hours=5), "t")
    assert f"({start}-{start})" in value
