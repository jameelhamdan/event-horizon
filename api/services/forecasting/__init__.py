"""Forecasting package.

The deterministic event→symbol router (:mod:`services.forecasting.routing`) feeds
``Event.affected_indicators``. The prediction layer builds as-of feature frames
(:mod:`services.forecasting.features`), trains calibrated LightGBM classifier +
regressor models per horizon (:mod:`services.forecasting.model`), backtests them
walk-forward with ablation arms (:mod:`services.forecasting.backtest`), and reports
routing precision + return MAE for the capstone evaluation
(:mod:`services.forecasting.evaluate`).
"""
