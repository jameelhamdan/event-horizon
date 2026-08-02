"""Train every (symbol, horizon) pair's ``SymbolForecastModel`` over a panel —
the shared body of ``services.tasks.train_forecast_model_task`` (the daily cron
job) and ``manage.py train_and_backtest_forecast`` (the local/manual runner),
so retraining a panel isn't reimplemented per caller.
"""

import logging
from datetime import datetime, timedelta, timezone

logger = logging.getLogger(__name__)


def train_panel(symbols: list[str], horizons: list[int], frame=None, router: str | None = None,
                use_gate: bool = False) -> dict:
    """Fit + persist a ``SymbolForecastModel`` for every symbol x horizon pair.

    ``frame`` lets a caller that already built a training frame (e.g. to reuse
    it for a subsequent backtest) pass it straight through instead of paying to
    rebuild it; otherwise one is built covering ``settings.FORECAST_TRAIN_WINDOW_DAYS``
    (+ 60d lookback for feature warm-up) ending now. ``router`` is forwarded to
    ``build_training_frame`` ('rules' to train only against rule-routed events,
    None for every event regardless of router).

    ``use_gate=True`` builds both an events and a price-only frame and picks
    per (symbol, horizon) via ``gating.events_enabled`` — see ``gating.py``'s
    module docstring for why: applying event features uniformly across the panel
    helped in only 1 of 8 pairs on the leak-free backtest (GC=F h1), the same
    per-symbol heterogeneity that already motivated per-symbol (not pooled)
    models. Incompatible with a caller-supplied ``frame`` (gating needs both
    variants) — pass ``frame=None`` when ``use_gate=True``. Also consults
    ``gating.get_min_event_weight`` per pair — a pair with a validated
    non-default routing-confidence floor (currently just GC=F h1, min_weight=0.3,
    see ``forecast_models/min_event_weight_overrides.json``) gets its own
    events frame built at that threshold instead of the global default.

    A (symbol, horizon) pair with not-enough/imbalanced data raises RuntimeError
    from ``SymbolForecastModel.train`` — logged and skipped rather than aborting
    the whole panel, since one thin symbol shouldn't block the rest from training.

    Returns ``{'trained': int, 'skipped': [(symbol, horizon, reason), ...]}``.
    """
    from django.conf import settings

    from . import features as feat
    from .model import SymbolForecastModel

    min_weight = settings.FORECAST_MIN_EVENT_WEIGHT

    if use_gate:
        if frame is not None:
            raise ValueError('train_panel: use_gate=True requires frame=None (gating needs both variants)')
        from .gating import get_min_event_weight

        end = datetime.now(timezone.utc)
        start = end - timedelta(days=settings.FORECAST_TRAIN_WINDOW_DAYS + 60)
        frame_events = feat.build_training_frame(symbols, start, end, horizons, include_events=True,
                                                 router=router, min_event_weight=min_weight)
        frame_price = feat.build_training_frame(symbols, start, end, horizons, include_events=False)

        override_weights = {
            get_min_event_weight(symbol, horizon)
            for symbol in symbols for horizon in horizons
        } - {None, min_weight}
        override_frames = {
            w: feat.build_training_frame(symbols, start, end, horizons, include_events=True,
                                          router=router, min_event_weight=w)
            for w in override_weights
        }
    elif frame is None:
        end = datetime.now(timezone.utc)
        start = end - timedelta(days=settings.FORECAST_TRAIN_WINDOW_DAYS + 60)
        frame = feat.build_training_frame(symbols, start, end, horizons, include_events=True,
                                          router=router, min_event_weight=min_weight)

    trained = 0
    skipped: list[tuple[str, int, str]] = []
    if use_gate:
        if frame_events.empty and frame_price.empty:
            return {'trained': trained, 'skipped': skipped}
    elif frame.empty:
        return {'trained': trained, 'skipped': skipped}

    for symbol in symbols:
        for horizon in horizons:
            if use_gate:
                from .gating import events_enabled

                if not events_enabled(symbol, horizon):
                    chosen = frame_price
                else:
                    override_w = get_min_event_weight(symbol, horizon)
                    chosen = override_frames[override_w] if override_w in override_frames else frame_events
            else:
                chosen = frame
            try:
                SymbolForecastModel(symbol, horizon).train(chosen)
                trained += 1
            except RuntimeError as exc:
                logger.warning('[forecast] train %s h%d skipped: %s', symbol, horizon, exc)
                skipped.append((symbol, horizon, str(exc)))
    return {'trained': trained, 'skipped': skipped}
