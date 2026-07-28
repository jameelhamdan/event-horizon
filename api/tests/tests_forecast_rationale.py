"""Dependency-light self-tests for services/forecasting/rationale.py — the
decay-weighted top-events ranking and the LLM-with-fallback sentence
generator behind each forecast's plain-English rationale.

Run standalone:
    DJANGO_SETTINGS_MODULE=settings.base python -m tests.tests_forecast_rationale
"""

from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

from tests._runner import bootstrap_django, run

bootstrap_django()

T0 = datetime(2026, 1, 10, tzinfo=timezone.utc)


def _event_row(title, symbol, weight, age_days, location_name=None, category='economic'):
    return {
        'title': title,
        'location_name': location_name,
        'category': category,
        'latest_article_at': T0 - timedelta(days=age_days),
        'affected_indicators': [{'symbol': symbol, 'weight': weight}],
    }


def _mock_events(rows):
    return patch('core.models.Event.objects.filter', return_value=MagicMock(values=MagicMock(return_value=rows)))


def test_top_events_ranks_by_decayed_weight():
    from services.forecasting.rationale import top_events_for_symbol
    rows = [
        _event_row('Old big move', 'GC=F', 1.0, age_days=6),      # heavily decayed
        _event_row('Recent small move', 'GC=F', 0.2, age_days=0),  # fresh, small
        _event_row('Recent big move', 'GC=F', 0.8, age_days=0.5),  # fresh, large — should win
    ]
    with _mock_events(rows):
        top = top_events_for_symbol('GC=F', T0)
    assert top[0]['title'] == 'Recent big move'


def test_top_events_excludes_other_symbols():
    from services.forecasting.rationale import top_events_for_symbol
    rows = [_event_row('Oil-only event', 'CL=F', 0.9, age_days=0)]
    with _mock_events(rows):
        top = top_events_for_symbol('GC=F', T0)
    assert top == []


def test_top_events_respects_top_n():
    from services.forecasting.rationale import top_events_for_symbol
    rows = [_event_row(f'Event {i}', 'GC=F', 0.5, age_days=i) for i in range(5)]
    with _mock_events(rows):
        top = top_events_for_symbol('GC=F', T0, top_n=2)
    assert len(top) == 2


def test_fallback_sentence_with_no_events():
    from services.forecasting.rationale import _fallback_sentence
    text = _fallback_sentence('up', [])
    assert 'price history alone' in text


def test_fallback_sentence_names_top_event():
    from services.forecasting.rationale import _fallback_sentence
    events = [{'title': 'OPEC+ cuts output', 'location_name': 'Vienna', 'weight': 0.8}]
    text = _fallback_sentence('up', events)
    assert 'OPEC+ cuts output' in text
    assert 'Vienna' in text


def test_generate_rationale_skips_llm_when_no_events():
    from services.forecasting.rationale import generate_rationale
    with patch('services.llm.get_llm_service') as mock_llm:
        text = generate_rationale('GC=F', 'up', 1.2, [])
    mock_llm.assert_not_called()
    assert 'price history alone' in text


def test_generate_rationale_falls_back_on_llm_error():
    from services.forecasting.rationale import generate_rationale
    events = [{'title': 'Central bank surprise hike', 'location_name': None, 'weight': -0.6}]
    with patch('services.llm.get_llm_service', side_effect=RuntimeError('provider down')):
        text = generate_rationale('EURUSD=X', 'down', -0.8, events)
    assert 'Central bank surprise hike' in text


def test_generate_rationale_uses_llm_output_on_success():
    from services.forecasting.rationale import generate_rationale
    events = [{'title': 'Central bank surprise hike', 'location_name': None, 'weight': -0.6}]
    fake_llm = MagicMock()
    fake_llm.chat.return_value = 'Likely driven by the surprise rate hike.'
    with patch('services.llm.get_llm_service', return_value=fake_llm):
        text = generate_rationale('EURUSD=X', 'down', -0.8, events)
    assert text == 'Likely driven by the surprise rate hike.'


# ── Runner ────────────────────────────────────────────────────────────────────

_TESTS = [
    test_top_events_ranks_by_decayed_weight,
    test_top_events_excludes_other_symbols,
    test_top_events_respects_top_n,
    test_fallback_sentence_with_no_events,
    test_fallback_sentence_names_top_event,
    test_generate_rationale_skips_llm_when_no_events,
    test_generate_rationale_falls_back_on_llm_error,
    test_generate_rationale_uses_llm_output_on_success,
]


if __name__ == '__main__':
    run(_TESTS)
