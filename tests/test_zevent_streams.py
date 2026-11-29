"""Zevent's streamers split between LAN and online, and their viewers (P48).

The live list is a trimmed zevent.fr payload (``tests/data/zevent/live.json``);
the LAN/online index is what the stats API gives the extension.
"""

import json
from pathlib import Path

from features.zevent.stats import LAN, ONLINE
from features.zevent.streams import categorize, viewers_by_location

STREAMS = json.loads((Path(__file__).parent / "data/zevent/live.json").read_text("utf-8"))
# From the stats API: ZeratoR and Ponce are at the LAN; the others are remote.
INDEX = {"zerator": LAN, "ponce": LAN, "bagherajones": ONLINE, "aypierre": ONLINE}
LIVE = {"zerator", "aypierre", "zelda_fan"}


def test_each_streamer_on_their_side_with_the_counts():
    split = categorize(STREAMS, INDEX, LIVE)
    assert list(split[LAN]) == ["ZeratoR", "Antoine Daniel", "Ponce"]
    assert split["_totals"] == {LAN: 3, ONLINE: 4}
    zerator = split[LAN]["ZeratoR"]
    assert (zerator.twitch_name, zerator.is_online, zerator.donation_amount) == (
        "zerator",
        True,
        120000.5,
    )
    assert split[ONLINE]["Zelda"].donation_amount == 0.0  # a malformed amount counts as 0


def test_online_live_first_then_the_biggest_fundraisers_then_by_name():
    online = list(categorize(STREAMS, INDEX, LIVE)[ONLINE])
    # Live: Aypierre (0 €) and Zelda (0 €), by name; then Baghera (90 000 €), then the rest.
    assert online == ["Aypierre", "Zelda", "Baghera", "Inconnue"]


def test_the_viewers_on_each_side():
    viewers = {"zerator": 25000, "ponce": 3100, "aypierre": 1200, "zelda_fan": 15}
    assert viewers_by_location(STREAMS, INDEX, viewers) == {
        "LAN": "28 100",
        "Online": "1 215",
        "Total": "29 315",
    }
    assert viewers_by_location([], INDEX, viewers) == {"LAN": "0", "Online": "0", "Total": "0"}


def test_nothing_live_yet():
    empty = categorize([], {}, set())
    assert empty == {LAN: {}, ONLINE: {}, "_totals": {LAN: 0, ONLINE: 0}}
