"""One-off refresh: retrain every panel (symbol, horizon) model and regenerate the
current Forecast rows, at deploy time rather than waiting for the next daily cron
cycle (train_forecast_model_task/run_forecast_task, crontab, both ~daily).

Why this can't wait for the next cron cycle: this release changes what actually gets
trained, not just adds a feature that's inert until first exercised — production's
existing forecast_models/*.joblib artifacts were last trained under the pre-this-session
call path (services/tasks.py::train_forecast_model_task used to call train_panel() with
no router/use_gate args at all, so the events on/off gate and the validated GC=F 1d
min_event_weight override existed in code but were never actually applied in production
— see services/forecasting/gating.py's module docstring). Until retrained, the live
site's models and served Forecast rows don't reflect any of this release's forecasting
changes (events-gating, the volatility-magnitude head, the confidence-gate retraction).

Also fixes a real train/serve skew this same investigation surfaced: run_forecast_task
used to build one shared feature matrix at settings.FORECAST_MIN_EVENT_WEIGHT (the
global default) for every symbol, even for GC=F 1d, whose model is trained on a
stricter, per-pair-overridden event filter (min_weight=0.3). Predicting with a feature
distribution the model wasn't trained on for that pair defeats the point of the
override — run_forecast_task now builds an extra feature matrix per distinct override
weight and uses it for the pairs that have one, same pattern training.py::train_panel
already uses. This migration is what makes that fix take effect immediately instead of
silently at the next scheduled run.

Calls the actual task functions directly (not enqueued — Celery worker availability
at migration time isn't guaranteed, and this needs to happen synchronously as part of
this deploy) so this is exactly what a worker would do on its own schedule, just run
once, now. Respects settings.FORECAST_ENABLED — a no-op if forecasting is disabled.

Not gated to specific symbols/horizons — reruns the full current panel
(services.forecasting.routing.get_panel_symbols, settings.FORECAST_HORIZONS_DAYS),
consistent with what the real scheduled tasks already do every day.
"""
from django.db import migrations


def retrain_and_refresh_forecasts(apps, schema_editor):
    from services.tasks import run_forecast_task, train_forecast_model_task

    trained = train_forecast_model_task()
    forecasts = run_forecast_task()
    print(f'[0035] trained {trained} model(s), wrote {forecasts} forecast row(s)')  # noqa: T201 — migration output


def noop(apps, schema_editor):
    # Not reversible — retraining overwrites the previous .joblib artifacts in place,
    # and there is no snapshot of "the model as it was before this migration ran" to
    # restore. Same convention as 0029/0030's reverse_code.
    pass


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0034_forecast_volatility_signal_validated'),
    ]

    operations = [
        migrations.RunPython(retrain_and_refresh_forecasts, reverse_code=noop),
    ]
