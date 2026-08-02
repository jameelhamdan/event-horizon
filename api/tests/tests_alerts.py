"""Dependency-light self-tests for alerts/tasks.py::check_move_alerts_task —
threshold comparison, cooldown gating, and that the rationale is generated the
same way the forecast pipeline already does.

Run standalone:
    DJANGO_SETTINGS_MODULE=settings.base python -m tests.tests_alerts
"""

from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.utils import timezone

from tests._runner import bootstrap_django, run

bootstrap_django()


def _sub(email='a@example.com', symbol='GC=F', threshold_pct=3.0, is_active=True, last_alerted_at=None):
    sub = SimpleNamespace(
        email=email, symbol=symbol, threshold_pct=threshold_pct, is_active=is_active,
        last_alerted_at=last_alerted_at, save=MagicMock(),
    )
    return sub


def _tick(change_pct):
    return SimpleNamespace(change_pct=change_pct)


def _mock_environment(symbols, subs_by_symbol, tick_by_symbol):
    """Patches AlertSubscription.objects and PriceTick.objects to the shapes
    check_move_alerts_task's query chain expects."""
    sub_manager = MagicMock()
    distinct_mock = MagicMock()
    distinct_mock.distinct.return_value = symbols
    values_list_mock = MagicMock()
    values_list_mock.values_list.return_value = distinct_mock

    def filter_side_effect(*args, **kwargs):
        if kwargs.get('is_active') is True and 'symbol' not in kwargs:
            return values_list_mock
        symbol = kwargs.get('symbol')
        return subs_by_symbol.get(symbol, [])

    sub_manager.filter.side_effect = filter_side_effect

    tick_manager = MagicMock()

    def tick_filter_side_effect(*args, **kwargs):
        symbol = kwargs.get('symbol')
        qs = MagicMock()
        qs.order_by.return_value.first.return_value = tick_by_symbol.get(symbol)
        return qs

    tick_manager.filter.side_effect = tick_filter_side_effect

    return (
        patch('alerts.models.AlertSubscription.objects', sub_manager),
        patch('core.models.PriceTick.objects', tick_manager),
    )


def _mock_rationale(top_events=None):
    return (
        patch('services.forecasting.rationale.top_events_for_symbol', return_value=top_events or []),
        patch('services.forecasting.rationale.generate_rationale', return_value='Likely driven by news.'),
    )


def test_disabled_flag_short_circuits():
    from alerts.tasks import check_move_alerts_task
    with patch('django.conf.settings.ALERTS_ENABLED', False):
        result = check_move_alerts_task()
    assert result == {'checked': 0, 'alerted': 0}


def test_triggers_alert_over_threshold():
    from alerts.tasks import check_move_alerts_task
    sub = _sub(threshold_pct=3.0)
    p1, p2 = _mock_environment(['GC=F'], {'GC=F': [sub]}, {'GC=F': _tick(5.0)})
    r1, r2 = _mock_rationale()
    with patch('django.conf.settings.ALERTS_ENABLED', True), p1, p2, r1, r2, \
         patch('alerts.mailer.send_move_alert_email', return_value=True) as mock_send:
        result = check_move_alerts_task()
    mock_send.assert_called_once()
    assert result == {'checked': 1, 'alerted': 1}
    assert sub.save.called


def test_skips_alert_under_threshold():
    from alerts.tasks import check_move_alerts_task
    sub = _sub(threshold_pct=3.0)
    p1, p2 = _mock_environment(['GC=F'], {'GC=F': [sub]}, {'GC=F': _tick(1.0)})
    r1, r2 = _mock_rationale()
    with patch('django.conf.settings.ALERTS_ENABLED', True), p1, p2, r1, r2, \
         patch('alerts.mailer.send_move_alert_email') as mock_send:
        result = check_move_alerts_task()
    mock_send.assert_not_called()
    assert result == {'checked': 1, 'alerted': 0}


def test_respects_cooldown():
    from alerts.tasks import check_move_alerts_task
    recent = timezone.now() - timedelta(hours=1)
    sub = _sub(threshold_pct=3.0, last_alerted_at=recent)
    p1, p2 = _mock_environment(['GC=F'], {'GC=F': [sub]}, {'GC=F': _tick(5.0)})
    r1, r2 = _mock_rationale()
    with patch('django.conf.settings.ALERTS_ENABLED', True), p1, p2, r1, r2, \
         patch('alerts.mailer.send_move_alert_email') as mock_send:
        result = check_move_alerts_task()
    mock_send.assert_not_called()
    assert result == {'checked': 1, 'alerted': 0}


def test_cooldown_expired_allows_realert():
    from alerts.tasks import check_move_alerts_task
    old = timezone.now() - timedelta(hours=7)
    sub = _sub(threshold_pct=3.0, last_alerted_at=old)
    p1, p2 = _mock_environment(['GC=F'], {'GC=F': [sub]}, {'GC=F': _tick(5.0)})
    r1, r2 = _mock_rationale()
    with patch('django.conf.settings.ALERTS_ENABLED', True), p1, p2, r1, r2, \
         patch('alerts.mailer.send_move_alert_email', return_value=True) as mock_send:
        result = check_move_alerts_task()
    mock_send.assert_called_once()
    assert result == {'checked': 1, 'alerted': 1}


def test_skips_symbol_with_no_price_tick():
    from alerts.tasks import check_move_alerts_task
    sub = _sub()
    p1, p2 = _mock_environment(['GC=F'], {'GC=F': [sub]}, {})
    r1, r2 = _mock_rationale()
    with patch('django.conf.settings.ALERTS_ENABLED', True), p1, p2, r1, r2, \
         patch('alerts.mailer.send_move_alert_email') as mock_send:
        result = check_move_alerts_task()
    mock_send.assert_not_called()
    assert result == {'checked': 0, 'alerted': 0}


def test_uses_rationale_pipeline():
    """The rationale must come from the same top_events_for_symbol/generate_rationale
    path the forecast pipeline and newsletter market section already use."""
    from alerts.tasks import check_move_alerts_task
    sub = _sub(threshold_pct=3.0)
    p1, p2 = _mock_environment(['GC=F'], {'GC=F': [sub]}, {'GC=F': _tick(4.2)})
    events = [{'title': 'OPEC+ cuts output', 'location_name': 'Vienna', 'weight': 0.8}]
    with patch('django.conf.settings.ALERTS_ENABLED', True), p1, p2, \
         patch('services.forecasting.rationale.top_events_for_symbol', return_value=events) as mock_top, \
         patch('services.forecasting.rationale.generate_rationale', return_value='Driven by OPEC+.') as mock_gen, \
         patch('alerts.mailer.send_move_alert_email', return_value=True) as mock_send:
        check_move_alerts_task()
    mock_top.assert_called_once()
    mock_gen.assert_called_once()
    assert mock_gen.call_args.args[0] == 'GC=F'
    assert mock_send.call_args.args[2] == 'Driven by OPEC+.'
    assert mock_send.call_args.args[3] == events


# ── Runner ────────────────────────────────────────────────────────────────────

_TESTS = [
    test_disabled_flag_short_circuits,
    test_triggers_alert_over_threshold,
    test_skips_alert_under_threshold,
    test_respects_cooldown,
    test_cooldown_expired_allows_realert,
    test_skips_symbol_with_no_price_tick,
    test_uses_rationale_pipeline,
]


if __name__ == '__main__':
    run(_TESTS)
