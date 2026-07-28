"""Dependency-light self-tests for services/topics/_dates.py's
parse_approximate_date — turns free-form date hints scraped from topic
sources into timezone-aware datetimes.

Run standalone:
    DJANGO_SETTINGS_MODULE=settings.base python -m tests.tests_topics_dates
"""

from datetime import datetime, timezone

from tests._runner import bootstrap_django, run

bootstrap_django()


def test_parses_month_and_year():
    from services.topics._dates import parse_approximate_date
    assert parse_approximate_date('March 2025') == datetime(2025, 3, 1, tzinfo=timezone.utc)


def test_month_name_is_case_insensitive():
    from services.topics._dates import parse_approximate_date
    assert parse_approximate_date('OCTOBER 2019') == datetime(2019, 10, 1, tzinfo=timezone.utc)


def test_month_without_year_uses_current_year():
    from services.topics._dates import parse_approximate_date
    result = parse_approximate_date('sometime in July')
    now = datetime.now(timezone.utc)
    assert result == datetime(now.year, 7, 1, tzinfo=timezone.utc)


def test_year_only_falls_back_to_january_first():
    from services.topics._dates import parse_approximate_date
    assert parse_approximate_date('the 2014 crisis') == datetime(2014, 1, 1, tzinfo=timezone.utc)


def test_no_recognizable_date_returns_none():
    from services.topics._dates import parse_approximate_date
    assert parse_approximate_date('an ongoing situation') is None


def test_empty_string_returns_none():
    from services.topics._dates import parse_approximate_date
    assert parse_approximate_date('') is None


def test_none_input_returns_none():
    from services.topics._dates import parse_approximate_date
    assert parse_approximate_date(None) is None


# ── Runner ────────────────────────────────────────────────────────────────────

_TESTS = [
    test_parses_month_and_year,
    test_month_name_is_case_insensitive,
    test_month_without_year_uses_current_year,
    test_year_only_falls_back_to_january_first,
    test_no_recognizable_date_returns_none,
    test_empty_string_returns_none,
    test_none_input_returns_none,
]


if __name__ == '__main__':
    run(_TESTS)
