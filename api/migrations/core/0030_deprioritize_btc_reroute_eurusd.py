"""Deprioritize BTC-USD as a forecast target and re-route existing events so they
pick up the new EURUSD=X routing rules (services/forecasting/routing.py).

Context: EURUSD=X is one of the panel symbols (services/market_symbols.py::get_panel_symbols,
MarketSymbol.is_forecast=True) but had zero routing rules anywhere before this change —
not in CATEGORY_REGION_RULES, CATEGORY_DEFAULTS, or SYMBOL_AFFINITY. services/forecasting/
features.py::_event_features only fills a symbol's event features when an event's weight
for that symbol is non-zero, so every training row for EURUSD=X had every evw_*/cat_*/
topic_* feature stuck at exactly 0.0 — it was training on price-only features while
labeled as "price + events". routing.py now routes EURUSD=X (as the inverse of DX-Y.NYB)
for economic/political events; this migration re-runs the deterministic rules router
(services.routing.route_events — no LLM/NLP, pure Python + bulk_update) over the existing
training-window Events so historical data reflects the fix too, without re-annotating or
re-classifying anything. Scoped to category in (economic, political) only — every other
category's routing is unchanged by this fix, so re-touching them would just rewrite
identical affected_indicators while bumping updated_on/stage_status for no benefit.

BTC-USD is separately deprioritized as a forecast target: its price action isn't
meaningfully news-driven the way the rest of this panel is, so it's dropped from
is_forecast rather than chasing routing rules for it.

Deliberately literal constants, not imported from settings/services — migrations are
immutable historical snapshots (same convention as 0026-0029), so they hardcode their
own values rather than importing live constants that application code could later
change out from under an already-applied migration. Keep TRAIN_WINDOW_DAYS in sync with
settings.FORECAST_TRAIN_WINDOW_DAYS by hand if it ever changes.
"""
from datetime import timedelta

from django.db import migrations
from django.utils import timezone

TRAIN_WINDOW_DAYS = 540 + 60  # FORECAST_TRAIN_WINDOW_DAYS + buffer, settings/base.py


def deprioritize_btc_and_reroute(apps, schema_editor):
    from services.routing import route_events

    MarketSymbol = apps.get_model('core', 'MarketSymbol')
    Event = apps.get_model('core', 'Event')

    MarketSymbol.objects.filter(symbol='BTC-USD').update(is_forecast=False)

    cutoff = timezone.now() - timedelta(days=TRAIN_WINDOW_DAYS)
    events = list(Event.objects.filter(started_at__gte=cutoff, category__in=['economic', 'political']))
    if events:
        route_events(events)


def noop(apps, schema_editor):
    # Not cleanly reversible — previous affected_indicators/is_forecast values aren't
    # recorded anywhere to restore. Same convention as 0029's reverse_code.
    pass


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0029_priority_backfill_fc_train_2026_07_fix'),
    ]

    operations = [
        migrations.RunPython(deprioritize_btc_and_reroute, reverse_code=noop),
    ]
