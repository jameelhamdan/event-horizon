"""Evidence-gated events-arm deployment: decide per (symbol, horizon) whether the
served ``SymbolForecastModel`` should train on rule-routed event features at all,
instead of applying them uniformly across a panel where they demonstrably help in
some pairs and hurt in others.

This is the same heterogeneity ``model.py``'s docstring already documents driving
the switch to per-symbol (not pooled) models — see capstone/presentation/PRESENTATION.MD §13.5: "at the 5-day
horizon SPY and EUR/USD get a real accuracy/ROC-AUC lift from the routed-event
signal, while Crude Oil is actively hurt by it." The correct per-symbol leak-free
backtest run this session (``run_backtest(symbols=[symbol], ...)`` per symbol —
NOT the pooled multi-symbol shortcut, which trains one shared classifier across
symbols via sym_* one-hot columns and does not reflect the actually-served
architecture) found events beating price-only in only 1 of 8 panel pairs
(GC=F h1, itself not significant at p<0.05). Gating on that evidence is still a
real improvement over applying events everywhere: by construction, per-pair
best-of-two selection can only match or beat either uniform policy on the data
it was decided from.
"""

import json
import logging
import os

logger = logging.getLogger(__name__)

_gate_cache: dict[tuple[str, int], bool] | None = None
_min_weight_cache: dict[tuple[str, int], float] | None = None


def clear_gate_cache() -> None:
    global _gate_cache
    _gate_cache = None


def clear_min_event_weight_cache() -> None:
    global _min_weight_cache
    _min_weight_cache = None


def _gate_path() -> str:
    from django.conf import settings

    return os.path.join(settings.FORECAST_MODEL_DIR, 'events_gate.json')


def events_enabled(symbol: str, horizon: int) -> bool:
    """Whether the events-arm (router='rules') frame should train this symbol's
    served model for this horizon. No artifact yet -> False (price-only) — matches
    the honest finding that events helped in only 1 of 8 panel pairs so far; a
    pair with no evidence gets the conservative default, not an assumed win."""
    global _gate_cache
    if _gate_cache is None:
        try:
            with open(_gate_path(), encoding='utf-8') as fh:
                data = json.load(fh)
            _gate_cache = {(row['symbol'], row['horizon']): row['enabled'] for row in data.get('gate', [])}
        except Exception:  # noqa: BLE001 — no artifact yet, or unreadable: fall back cleanly
            _gate_cache = {}
    return _gate_cache.get((symbol, horizon), False)


def _min_weight_path() -> str:
    from django.conf import settings

    return os.path.join(settings.FORECAST_MODEL_DIR, 'min_event_weight_overrides.json')


def get_min_event_weight(symbol: str, horizon: int) -> float | None:
    """Per-pair override of ``settings.FORECAST_MIN_EVENT_WEIGHT``, for pairs where a
    higher routing-confidence floor was specifically validated (see ``_load_events``'s
    docstring in ``features.py`` for the underlying grid-test finding). Returns None
    when no override exists — callers should fall back to the global default, not
    assume every pair benefits from the same non-default threshold."""
    global _min_weight_cache
    if _min_weight_cache is None:
        try:
            with open(_min_weight_path(), encoding='utf-8') as fh:
                data = json.load(fh)
            _min_weight_cache = {
                (row['symbol'], row['horizon']): float(row['min_weight']) for row in data.get('overrides', [])
            }
        except Exception:  # noqa: BLE001 — no artifact yet, or unreadable: no overrides, not an error
            _min_weight_cache = {}
    return _min_weight_cache.get((symbol, horizon))


def write_min_event_weight_overrides(rows: list[dict]) -> str:
    """Persist per-pair min_event_weight overrides to the stable path
    ``get_min_event_weight`` loads from."""
    from datetime import datetime, timezone

    from django.conf import settings

    payload = {'generated_at': datetime.now(timezone.utc).isoformat(), 'overrides': rows}
    path = _min_weight_path()
    os.makedirs(settings.FORECAST_MODEL_DIR, exist_ok=True)
    with open(path, 'w', encoding='utf-8') as fh:
        json.dump(payload, fh, indent=2, default=str)
    clear_min_event_weight_cache()
    logger.info('[min-event-weight] %d override(s) written -> %s', len(rows), path)
    return path


def compute_events_gate(symbols: list[str], horizons: list[int], years: float, step_days: int = 21) -> list[dict]:
    """Run the per-symbol leak-free backtest comparison (one ``run_backtest`` call
    per symbol — never pooled, see module docstring) and decide, for each
    (symbol, horizon), whether events beat price-only (``delta > 0`` on the
    paired-bootstrap accuracy comparison). Does not persist — see
    ``write_events_gate``."""
    from .backtest import run_backtest

    rows = []
    for symbol in symbols:
        report = run_backtest(symbols=[symbol], years=years, step_days=step_days)
        if 'error' in report:
            logger.warning('[events-gate] %s: %s', symbol, report['error'])
            continue
        for h in horizons:
            arms = report['results'].get(f'h{h}', {})
            sig = (arms.get('significance') or {}).get('events_vs_price_only', {})
            acc = sig.get('accuracy') or {}
            delta = acc.get('delta')
            rows.append({
                'symbol': symbol, 'horizon': h,
                'enabled': bool(delta is not None and delta > 0),
                'delta': delta, 'p_value': acc.get('p_value'),
                'price_only_accuracy': arms.get('price_only', {}).get('accuracy'),
                'events_accuracy': arms.get('price_plus_rule_events', {}).get('accuracy'),
            })
    return rows


def write_events_gate(rows: list[dict]) -> str:
    """Persist the gate decision to the stable path ``events_enabled`` loads from
    (same directory model.py's joblib artifacts and routing_calibration.py's
    weights live in) plus a timestamped copy via the shared ``write_report``
    pattern."""
    from datetime import datetime, timezone

    from django.conf import settings

    from services.utils import write_report

    payload = {'generated_at': datetime.now(timezone.utc).isoformat(), 'gate': rows}
    path = _gate_path()
    os.makedirs(settings.FORECAST_MODEL_DIR, exist_ok=True)
    with open(path, 'w', encoding='utf-8') as fh:
        json.dump(payload, fh, indent=2, default=str)

    write_report('events_gate', f'{payload["generated_at"].replace(":", "")}.json', payload)
    clear_gate_cache()

    n_enabled = sum(1 for r in rows if r['enabled'])
    logger.info('[events-gate] %d/%d pair(s) enabled -> %s', n_enabled, len(rows), path)
    return path
