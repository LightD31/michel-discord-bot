"""A number read from a setting, brought within bounds (P49: one helper for seven copies)."""

import math

import pytest

from src.core.text import clamp_float, clamp_int


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (12, 12),
        ("12", 12),  # the dashboard writes numbers as JSON, some as text
        (12.7, 12),
        ("12.7", 12),
        (-5, 1),
        (500, 31),
        (None, 14),
        ("douze", 14),
        (float("inf"), 14),
        (True, 1),
    ],
)
def test_a_whole_number_within_bounds(value, expected):
    assert clamp_int(value, 14, 1, 31) == expected


def test_no_ceiling_without_high():
    assert clamp_int(10**9, 30, 10) == 10**9 and clamp_int(3, 30, 10) == 10


def test_a_decimal_within_bounds():
    assert clamp_float("0.4", 1.0, 0.0, 1.0) == 0.4
    assert clamp_float(-2, 1.0, 0.0) == 0.0 and clamp_float(7, 1.0, 0.0, 1.0) == 1.0
    assert clamp_float(math.nan, 0.5, 0.0) == 0.5 and clamp_float(None, 0.5, 0.0) == 0.5
