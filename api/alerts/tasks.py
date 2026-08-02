"""Task function for the move-alert threshold check.

Business logic lives inline here (it's a single small periodic comparison,
same shape as services.tasks.pipeline_health_task) — this is the only Celery
entry point for the alerts app.
"""

import logging
from datetime import timedelta

from celery import shared_task
from django.conf import settings
from django.utils import timezone

from services.tasks import _log_task

logger = logging.getLogger(__name__)

# Avoid re-alerting every tick (every 30 min) on a single sustained move.
COOLDOWN = timedelta(hours=6)


@shared_task
@_log_task
def check_move_alerts_task() -> dict:
    """For each symbol with an active AlertSubscription, compare the latest
    PriceTick.change_pct against each subscription's threshold_pct. Triggered
    subscriptions get an email bundling the causing event(s) + rationale
    (services.forecasting.rationale — same source the forecast pipeline and
    newsletter market section already use), gated by a 6h cooldown per
    subscription. Returns {'checked': N, 'alerted': M}."""
    if not settings.ALERTS_ENABLED:
        logger.info('[alerts] ALERTS_ENABLED is off — skipping check')
        return {'checked': 0, 'alerted': 0}

    from alerts.models import AlertSubscription
    from alerts.mailer import send_move_alert_email
    from core.models import PriceTick
    from services.forecasting import rationale as rationale_svc

    now = timezone.now()
    checked = 0
    alerted = 0

    symbols = AlertSubscription.objects.filter(is_active=True).values_list('symbol', flat=True).distinct()
    for symbol in symbols:
        latest = PriceTick.objects.filter(symbol=symbol).order_by('-occurred_at').first()
        if latest is None or latest.change_pct is None:
            continue

        subs = AlertSubscription.objects.filter(symbol=symbol, is_active=True)
        for sub in subs:
            checked += 1
            if abs(latest.change_pct) < sub.threshold_pct:
                continue
            if sub.last_alerted_at is not None and now - sub.last_alerted_at < COOLDOWN:
                continue

            top_events = rationale_svc.top_events_for_symbol(symbol, now)
            direction = 'up' if latest.change_pct >= 0 else 'down'
            rationale_text = rationale_svc.generate_rationale(symbol, direction, latest.change_pct, top_events)

            if send_move_alert_email(sub, latest.change_pct, rationale_text, top_events):
                sub.last_alerted_at = now
                sub.save(update_fields=['last_alerted_at'])
                alerted += 1

    return {'checked': checked, 'alerted': alerted}
