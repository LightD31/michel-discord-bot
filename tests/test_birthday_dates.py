"""Birthday dates: today's celebrations across timezones, 29 February, ages and order."""

from datetime import date, datetime

import pytest

from features.birthday import (
    NO_YEAR,
    BirthdayEntry,
    age_on,
    birthday_in_year,
    calendar_order,
    has_year,
    is_birthday,
    parse_birth_date,
    strip_year_from_format,
)


def entry(day: str, tz: str = "Europe/Paris") -> BirthdayEntry:
    return BirthdayEntry(user=1, date=day, timezone=tz)


def test_birthday_is_detected_on_the_members_own_date():
    alice = entry("14/07/1990")
    assert is_birthday(alice, date(2026, 7, 14))
    assert not is_birthday(alice, date(2026, 7, 13))
    assert not is_birthday(alice, date(2026, 7, 15))


def test_a_leap_day_birthday_is_celebrated_on_1_march_in_common_years():
    leap = entry("29/02/2000")
    assert birthday_in_year(leap.date, 2026) == date(2026, 3, 1)
    assert is_birthday(leap, date(2026, 3, 1))
    assert not is_birthday(leap, date(2026, 2, 28))
    assert is_birthday(leap, date(2028, 2, 29))
    assert not is_birthday(leap, date(2028, 3, 1))


def test_ages_count_full_years():
    born = datetime(2000, 7, 14)
    assert age_on(born, date(2026, 7, 13)) == 25
    assert age_on(born, date(2026, 7, 14)) == 26
    assert age_on(datetime(2000, 2, 29), date(2026, 3, 1)) == 26


def test_the_list_is_in_calendar_order_whatever_the_year():
    entries = [entry("01/03/1980"), entry("29/02/2004"), entry("31/12/1999"), entry("01/01/2010")]
    ordered = [e.date.strftime("%d/%m") for e in sorted(entries, key=calendar_order)]
    assert ordered == ["01/01", "29/02", "01/03", "31/12"]


def test_birth_dates_must_be_valid_and_not_in_the_future():
    today = date(2026, 3, 10)
    assert parse_birth_date("29/02/2000", today=today) == datetime(2000, 2, 29)
    with pytest.raises(ValueError, match="Exemples : 12/03, 12/03/1990, 12 mars"):
        parse_birth_date("2000-02-29", today=today)
    with pytest.raises(ValueError, match="Je n'ai pas compris « 29/02/2001 »"):
        parse_birth_date("29/02/2001", today=today)
    with pytest.raises(ValueError, match="futur"):
        parse_birth_date("11/03/2026", today=today)
    with pytest.raises(ValueError, match="année"):
        parse_birth_date("11/03/1904", today=today)


@pytest.mark.parametrize(
    ("text", "day", "with_year"),
    [
        ("12/03", (12, 3), False),
        ("12/03/1990", (12, 3), True),
        ("12 mars", (12, 3), False),
        ("1er mai 1985", (1, 5), True),
        ("29/02", (29, 2), False),  # kept in a leap year
        ("  12.3 ", (12, 3), False),
    ],
)
def test_the_year_is_optional(text, day, with_year):
    """ "12/03" is enough; the birthday is wished without an age."""
    parsed = parse_birth_date(text, today=date(2026, 3, 10))
    assert (parsed.day, parsed.month) == day
    assert has_year(parsed) is with_year
    assert parsed.year == (parsed.year if with_year else NO_YEAR)


def test_entries_reject_an_unknown_timezone():
    with pytest.raises(ValueError):
        entry("01/01/2000", tz="Mars/Olympus_Mons")


@pytest.mark.parametrize(
    ("pattern", "expected"),
    [
        ("d MMMM y", "d MMMM"),
        ("MMMM d, y", "MMMM d"),
        ("dd/MM/yyyy", "dd/MM"),
        ("y MMMM d", "MMMM d"),
    ],
)
def test_the_year_is_stripped_from_locale_formats(pattern, expected):
    assert strip_year_from_format(pattern) == expected


def test_the_list_writes_dates_in_french_unless_told_otherwise():
    """The default locale was en_US: French servers read "March 5" (Q10)."""
    from babel.dates import format_date, get_date_format

    from extensions.birthday import BirthdayConfig

    locale = BirthdayConfig.model_fields["birthdayGuildLocale"].default
    pattern = strip_year_from_format(str(get_date_format("long", locale=locale)))
    assert format_date(date(1990, 3, 5), pattern, locale=locale) == "5 mars"


def test_the_next_birthdays_start_today_and_wrap_into_next_year():
    from datetime import date, datetime

    from features.birthday import BirthdayEntry
    from features.birthday.dates import next_birthday, upcoming

    def entry(user, month, day, year=1990):
        return BirthdayEntry(user=user, date=datetime(year, month, day), timezone="Europe/Paris")

    today = date(2026, 11, 29)
    assert next_birthday(datetime(1990, 11, 29), today) == today
    assert next_birthday(datetime(1990, 1, 5), today) == date(2027, 1, 5)
    # 29 February: 1 March in a common year.
    assert next_birthday(datetime(2000, 2, 29), today) == date(2027, 3, 1)
    entries = [entry(1, 1, 5), entry(2, 12, 24), entry(3, 11, 29), entry(4, 6, 1)]
    assert [e.user for e, _ in upcoming(entries, today, 3)] == [3, 2, 1]
