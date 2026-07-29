"""Shared rolling-origin fold splitting for the forecasting layer's walk-forward
evaluations (backtest.py's three arms, evaluate.py's return-MAE walk-forward).

Rolling-origin, never peeking past the origin: at each origin t_o, train on rows
dated in (t_o - train_window_days, t_o] and predict rows dated in (t_o, t_o+step].
Extracted so the fold-splitting + leakage self-check lives in exactly one place
instead of being reimplemented per evaluation.
"""

from datetime import datetime, timedelta

from . import features as feat


def build_origins(start: datetime, end: datetime, step_days: int) -> list[datetime]:
    """Evenly spaced UTC origin timestamps from ``start`` to ``end``, ``step_days`` apart."""
    grid, cur = [], feat.to_utc_ts(start)
    end_ts = feat.to_utc_ts(end)
    while cur <= end_ts:
        grid.append(cur)
        cur += timedelta(days=step_days)
    return grid


def iter_folds(frame, origins: list[datetime], train_window_days: int):
    """Yield ``(origin, next_origin, train_df, test_df)`` for each consecutive
    pair of ``origins`` — train on rows dated in ``(origin - train_window_days,
    origin]``, test on rows dated in ``(origin, next_origin]``. Skips folds with
    an empty train or test slice. Self-checks for leakage (no training row dated
    at/after the origin) on every yielded fold.

    Callers apply their own per-evaluation minimum-size/class-balance skip logic
    on top of this — e.g. the model arm additionally requires >= 50 training rows
    and both classes present; this generator only guarantees non-empty slices and
    no leakage.
    """
    for i, origin in enumerate(origins[:-1]):
        nxt = origins[i + 1]
        lo = origin - timedelta(days=train_window_days)
        train = frame[(frame['date'] > lo) & (frame['date'] <= origin)]
        test = frame[(frame['date'] > origin) & (frame['date'] <= nxt)]
        if train.empty or test.empty:
            continue
        assert train['date'].max() <= origin < test['date'].min(), 'LEAKAGE: train/test overlap'
        yield origin, nxt, train, test
