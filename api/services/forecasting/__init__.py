"""Forecasting package.

The deterministic event→symbol router (:mod:`services.forecasting.routing`) feeds
``Event.affected_indicators``. The prediction layer builds as-of feature frames
(:mod:`services.forecasting.features`), trains calibrated LightGBM classifier +
regressor models per symbol x horizon (:mod:`services.forecasting.model`), and
trains a full panel of them in one call (:mod:`services.forecasting.training`,
shared by the daily cron task and ``manage.py train_and_backtest_forecast``).
Both the walk-forward backtest (:mod:`services.forecasting.backtest`) and the
capstone evaluation's return-MAE walk-forward (:mod:`services.forecasting.evaluate`)
split rolling-origin folds through the same generator
(:mod:`services.forecasting.walkforward`), so the two report routing precision +
directional accuracy / return MAE off one leakage-checked fold definition. For
local development against real data without database exposure,
:mod:`services.forecasting.data_sources` provides API/Mongo/CSV adapters that feed
the same features/model code unmodified — see ``manage.py sync_forecast_data`` and
``.claude/skills/train-forecast-local``.
"""
