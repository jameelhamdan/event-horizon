# Forecasting improvement plan — target 60%+ consistent directional accuracy

> This plan has two parts: **Part 1** is the routing/panel data-layer fix, implemented
> on the prod box. **Part 2** is syncing that box's changes over to the dev machine,
> where training/evaluation will actually happen once its own data is ready — keeping
> backtest/training CPU load off the live prod box.

## Part 1: routing/panel fix

### Context

The `fc_train_2026_07` backfill cohort (8,255 articles → ~5,413 events in the
training-eligible window) is annotated and mostly refined. But `evaluate_forecasting`/
`backtest.py` had never actually been run against it — there was no baseline number.
Digging into *why* the data might be under-delivering (rather than guessing at model
tuning) turned up a real, fixable gap:

- `EURUSD=X` is one of only 5 panel symbols (`services/market_symbols.py::get_panel_symbols`,
  backed by `MarketSymbol.is_forecast=True`), but it had **zero routing rules anywhere** —
  not in `CATEGORY_REGION_RULES`, `CATEGORY_DEFAULTS`, or `SYMBOL_AFFINITY`
  (`services/forecasting/routing.py`). Confirmed in `services/forecasting/features.py::_event_features`:
  a symbol only picks up event features when `weight = e['w'].get(symbol)` is non-zero
  (the `touches` check) — so every training row for `EURUSD=X`, across the entire
  history, had every `evw_*`/`cat_*`/`topic_*` feature stuck at exactly 0.0. The model
  had literally never seen a news signal for that symbol; it was trading on price-only
  features while mislabeled as "price + events."
- `general` category (22.6% of events, no rules) did **not** need a fix — the same
  `touches` gate already zeroes it out correctly for every symbol. Confirmed by reading
  the code; nothing to change there.
- `BTC-USD` is deprioritized as a forecast target — news-driven signal doesn't really
  apply to crypto's volatility, so it's dropped from the panel rather than routed to.
- Re-scoring historical events after a routing-rule change does **not** require any
  NLP/LLM reprocessing — `core/management/commands/route_events.py` already re-runs the
  deterministic rules router over existing `Event` rows and persists `affected_indicators`
  via `services/routing.route_events()`. This is a fast, CPU-cheap pass (no model
  inference), which is why this plan avoids re-annotating/re-classifying anything.
- Training itself is already scheduled daily at 05:00 (`train_forecast_model_task`,
  `api/crontab`) and reads `get_panel_symbols()` fresh each run — once the panel/routing
  data changes, the next scheduled retrain (or a manual `--sync` run) picks it up
  automatically.

**Still in the data-collection phase** (the fc_train_2026_07 refine-healing backlog was
still draining as of this plan). No training or evaluation runs are part of this plan —
those imply the data is "final enough" to learn from, which it isn't yet. This plan only
touches the routing/panel *data layer* so that whenever training/measurement happens
later, it's against corrected data instead of data with a known-broken symbol. All data
changes go through Django migrations (`api/migrations/core/`), matching this repo's
existing convention (see migrations 0025–0029, which already do exactly this shape of
RunPython bulk-update work).

### Changes made

**1. `services/forecasting/routing.py`** — added `EURUSD=X` routing, as the inverse of
`DX-Y.NYB` (dollar index), since a weaker dollar means a higher EUR/USD quote:
- `CATEGORY_REGION_RULES`: appended to `('economic', '', ...)`, `('political', 'us', ...)`,
  `('political', '', ...)`.
- `CATEGORY_DEFAULTS`: added to `'economic'` and `'political'` fallback lists.
- `SYMBOL_AFFINITY`: `('economic', 'EURUSD=X'): -0.7`, `('political', 'EURUSD=X'): -0.5`
  (inverse of `DX-Y.NYB`'s +0.8 / +0.6 in the same categories, damped since the
  relationship is indirect).
- `TOPIC_TO_SYMBOLS`: added to `'fed-rates'`, `'us-economy'`, `'us-china-trade'`,
  `'inflation'` (all already route to `DX-Y.NYB`).
- Deliberately left conflict/disaster/health alone — flagged as a follow-up hypothesis,
  not core scope, since the USD-safe-haven-flow link is weaker/less established than the
  macro one.

**2. `services/market_symbols.py`** — dropped `'BTC-USD'` from `_FALLBACK_PANEL` so the
hardcoded fallback matches the DB change in migration 0030 if `MarketSymbol` is ever
unreachable.

**3. `api/migrations/core/0030_deprioritize_btc_reroute_eurusd.py`** — new migration:
```python
from datetime import timedelta
from django.db import migrations
from django.utils import timezone

TRAIN_WINDOW_DAYS = 540 + 60  # FORECAST_TRAIN_WINDOW_DAYS + buffer, settings/base.py


def deprioritize_btc_and_reroute(apps, schema_editor):
    from services.routing import route_events  # deterministic, no LLM/NLP — cheap

    MarketSymbol = apps.get_model('core', 'MarketSymbol')
    Event = apps.get_model('core', 'Event')

    MarketSymbol.objects.filter(symbol='BTC-USD').update(is_forecast=False)

    cutoff = timezone.now() - timedelta(days=TRAIN_WINDOW_DAYS)
    events = list(Event.objects.filter(started_at__gte=cutoff))
    if events:
        route_events(events)  # recomputes affected_indicators with the new EURUSD=X rules


def noop(apps, schema_editor):
    pass  # not cleanly reversible, same convention as 0029's reverse_code


class Migration(migrations.Migration):
    dependencies = [('core', '0029_priority_backfill_fc_train_2026_07_fix')]
    operations = [migrations.RunPython(deprioritize_btc_and_reroute, reverse_code=noop)]
```
Note: `Event` uses a plain `MongoManager` (no soft-delete manager like `Article`'s
`AliveMongoManager`), so the 0026/0027 `is_deleted` pitfall documented in 0029 doesn't
apply here — no exclude/filter footgun to worry about.

Running `python manage.py migrate` applies this — pure Python rule recompute +
`bulk_update`, no LLM calls, no re-annotation, should take well under a minute for
~5,400 events.

**4. Tests** — additions for `api/tests/tests_forecasting_routing.py` mirroring the
existing pattern (`_patch_panel()`): asserting `EURUSD=X` appears in
`route_event_to_symbols('economic', ...)` and `route_event_to_symbols('political', 'US', ...)`,
and that `route_event_to_weighted_symbols` gives it a negative weight opposite
`DX-Y.NYB`'s sign on the same economic event. (On the prod box, the `tests/` directory
was root-owned with no write access and no interactive `sudo` available, so these
weren't committed there — the exact test functions to add are in this repo's session
scratch output; add them to that file and to its `_TESTS` list before running.)

### Deferred to a later phase (not part of this plan)
Once refine-healing finishes draining and the backfill data is actually final:
- Baseline walk-forward backtest, **per symbol** — `run_backtest(symbols=[sym], ...)`
  already supports this (`services/forecasting/backtest.py`), no new code needed. Compare
  `price_only` vs `price_plus_rule_events` arms and inspect the reliability-curve's outer
  bins (0.0–0.2 / 0.8–1.0 predicted probability) — that high-confidence subset, not pooled
  accuracy, is the realistic path to a tradeable 60%+ figure.
- Triggering `train_forecast_model_task` (scheduled daily at 05:00 regardless,
  `api/crontab` — no need to force it manually while still collecting data).
- Do not run either of these until data collection is done.

### What this plan deliberately does NOT do
- No re-annotation/re-classification of articles — the NLP layer isn't the problem here.
- No further backfill expansion — health/economic thinness (90/211 events in the
  training window) is a real-world rarity constraint, not something more scraping fixes.
- No conflict/disaster/health rules for EURUSD=X yet — no evidence basis for a specific
  weight; only add later if the deferred backtest suggests it's worth testing.
- No training or evaluation runs as part of this change.
- No promise that pooled accuracy hits 60% once measurement does happen — that's not how
  a single macro-news feature usually performs against an efficient-ish market. The
  realistic target is genuine separation between price-only and price+events arms for
  EURUSD/GC=F/CL=F/SPY, and a clearly profitable high-confidence subset via the
  reliability curve.

### Verification
- `python -m tests.tests_forecasting_routing` (once the new test cases above are added).
- `python -m tests.tests_forecast` — existing panel-validity test
  (`route_event_to_weighted_symbols` weights always valid) should still pass unchanged.
- `python manage.py migrate` runs cleanly; spot-check a handful of `Event` rows in the
  training window afterward to confirm `affected_indicators` now includes an `EURUSD=X`
  entry where the category is economic/political, and confirm
  `MarketSymbol.objects.get(symbol='BTC-USD').is_forecast` is now `False`.

## Part 2: hand-off to the dev machine (manual copy, no git push)

No commit/push involved — this plan file plus the changed files are meant to be copied
over by hand, since the dev machine has its own separate Mongo/Redis and this is a
manual transfer, not a git-based sync.

### Files to copy over
1. **Already staged before this plan, on the prod box**: `docker-compose.yml` (the
   `worker-heavy-refine` concurrency bump, 2→4 / memory 7g→12g, on top of an earlier
   1→2/3g→7g change made to unblock the fc_train_2026_07 refine-healing backlog) and
   `migrations/core/0029_priority_backfill_fc_train_2026_07_fix.py`.
2. **New, from Part 1 above**: `services/forecasting/routing.py`,
   `services/market_symbols.py`, `migrations/core/0030_deprioritize_btc_reroute_eurusd.py`.
3. **This file**: `FORECASTING_PLAN.md`.

### On the dev machine, after copying
- `docker compose up -d` (or the specific changed services) to pick up the
  `worker-heavy-refine` concurrency/memory bump, if dev runs the same compose stack.
- `python manage.py migrate` to apply 0029 and 0030 against **dev's own database**.
  Caveat: both migrations select articles/events from whatever already exists in that
  DB (`priority_backfill_batch` tagging in 0029, `Event.started_at` window in 0030's
  re-route). If dev doesn't already have an equivalent historical article/event
  backfill, these migrations will simply select 0 rows and no-op harmlessly (both are
  written idempotently, same as the existing 0026–0029 pattern) — they won't error,
  but won't do anything useful until dev has its own backfilled corpus.
- No other special setup beyond this repo's normal dev bootstrap (`api/.env` from
  `api/.env.example`, `TASK_QUEUE_ENABLED=false` if running without Redis/workers) —
  nothing in Part 1 adds a new dependency or env var.
- Training/evaluation (the "Deferred to a later phase" section above) happens on the
  dev machine once its own data is in a collected/final-enough state — not on the prod
  box, and not as part of this hand-off.
