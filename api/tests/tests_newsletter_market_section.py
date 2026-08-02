"""Dependency-light self-tests for the newsletter's "Markets Moved by Today's
News" section — services/forecasting/rationale.py::top_movers_today and
services/newsletter/generator.py::build_market_section.

Run standalone:
    DJANGO_SETTINGS_MODULE=settings.base python -m tests.tests_newsletter_market_section
"""

from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from tests._runner import bootstrap_django, run

bootstrap_django()

T0 = datetime(2026, 1, 10, tzinfo=timezone.utc)


def _forecast(symbol, predicted_change_pct, direction='up', rationale=''):
    return SimpleNamespace(
        symbol=symbol, predicted_change_pct=predicted_change_pct,
        direction=direction, rationale=rationale, generated_at=T0,
    )


def _mock_forecasts(rows):
    qs = MagicMock()
    qs.order_by.return_value = rows
    return patch('core.models.Forecast.objects.filter', return_value=qs)


def _mock_no_events():
    return patch('services.forecasting.rationale.top_events_for_symbol', return_value=[])


def _mock_events(symbol_to_events):
    def fake(symbol, as_of, top_n=3):
        return symbol_to_events.get(symbol, [])
    return patch('services.forecasting.rationale.top_events_for_symbol', side_effect=fake)


def test_top_movers_today_sorts_by_magnitude():
    from services.forecasting.rationale import top_movers_today
    rows = [_forecast('GC=F', 1.0), _forecast('CL=F', -3.5), _forecast('SPY', 0.5)]
    with _mock_forecasts(rows), _mock_no_events():
        movers = top_movers_today(T0)
    assert [m['symbol'] for m in movers] == ['CL=F', 'GC=F', 'SPY']


def test_top_movers_today_dedupes_by_symbol_keeping_latest():
    from services.forecasting.rationale import top_movers_today
    older = _forecast('GC=F', 1.0)
    older.generated_at = T0 - timedelta(hours=6)
    newer = _forecast('GC=F', 2.0)
    newer.generated_at = T0
    with _mock_forecasts([newer, older]), _mock_no_events():
        movers = top_movers_today(T0)
    assert len(movers) == 1
    assert movers[0]['predicted_change_pct'] == 2.0


def test_top_movers_today_falls_back_when_rationale_blank():
    from services.forecasting.rationale import top_movers_today
    rows = [_forecast('GC=F', 1.0, rationale='')]
    events = {'GC=F': [{'title': 'OPEC+ cuts output', 'location_name': 'Vienna', 'weight': 0.8}]}
    with _mock_forecasts(rows), _mock_events(events):
        movers = top_movers_today(T0)
    assert 'OPEC+ cuts output' in movers[0]['rationale']


def test_top_movers_today_respects_top_n():
    from services.forecasting.rationale import top_movers_today
    rows = [_forecast(f'SYM{i}', float(i)) for i in range(10)]
    with _mock_forecasts(rows), _mock_no_events():
        movers = top_movers_today(T0, top_n=3)
    assert len(movers) == 3


def test_build_market_section_none_when_no_mover_has_events():
    from services.newsletter.generator import build_market_section
    fake_movers = [{'symbol': 'GC=F', 'predicted_change_pct': 1.0, 'direction': 'up',
                     'rationale': 'price history alone', 'top_events': []}]
    with patch('services.forecasting.rationale.top_movers_today', return_value=fake_movers):
        section = build_market_section(date(2026, 1, 10))
    assert section is None


def test_build_market_section_builds_bullets():
    from services.newsletter.generator import build_market_section
    fake_movers = [{'symbol': 'GC=F', 'predicted_change_pct': 1.23, 'direction': 'up',
                     'rationale': 'Likely driven by OPEC+ cuts.',
                     'top_events': [{'title': 'OPEC+ cuts output'}]}]
    with patch('services.forecasting.rationale.top_movers_today', return_value=fake_movers):
        section = build_market_section(date(2026, 1, 10))
    assert section is not None
    assert section['category'] == 'markets'
    assert 'GC=F' in section['summary']
    assert '+1.23%' in section['summary']
    assert 'OPEC+ cuts' in section['summary']


# ── Runner ────────────────────────────────────────────────────────────────────

_TESTS = [
    test_top_movers_today_sorts_by_magnitude,
    test_top_movers_today_dedupes_by_symbol_keeping_latest,
    test_top_movers_today_falls_back_when_rationale_blank,
    test_top_movers_today_respects_top_n,
    test_build_market_section_none_when_no_mover_has_events,
    test_build_market_section_builds_bullets,
]


if __name__ == '__main__':
    run(_TESTS)
