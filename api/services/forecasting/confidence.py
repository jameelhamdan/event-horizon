"""Per-(symbol, horizon) confidence-gate thresholds for the served forecast.

Separate from ``gating.py``'s events-arm on/off gate: this is about whether a
*given prediction* is confident enough to trust, not which feature set trains
the model. Only "predict up" rules have ever validated — see the module
docstring's provenance note — so this never overrides the 'down' side of
``SymbolForecastModel.predict_rows``'s existing 0.55/0.45 direction split.

Provenance: thresholds below were discovered via a 3-block expanding
walk-forward check (discover on block1 -> validate on block2; discover on
block1+block2 -> validate on block3) against ~5 years of real panel data,
2026-07-31 — see capstone/results/ for the full session writeup. Only pairs
where BOTH validation checks independently cleared 55% accuracy are listed
here; every other (symbol, horizon) showed no robust confidence-gated edge
and should fall back to the model's default behavior (no gate).
"""
import json
import logging
import os

logger = logging.getLogger(__name__)

_gate_cache: dict[tuple[str, int], dict] | None = None


def _gate_path() -> str:
    from django.conf import settings

    return os.path.join(settings.FORECAST_MODEL_DIR, 'confidence_gates.json')


def clear_confidence_gate_cache() -> None:
    global _gate_cache
    _gate_cache = None


def get_confidence_gate(symbol: str, horizon: int) -> dict | None:
    """Return {'direction': 'up', 'threshold': float} if this (symbol, horizon)
    has a validated confidence gate, else None — callers should fall back to
    the model's default behavior when this returns None, not assume a gate."""
    global _gate_cache
    if _gate_cache is None:
        try:
            with open(_gate_path(), encoding='utf-8') as fh:
                data = json.load(fh)
            _gate_cache = {
                (row['symbol'], row['horizon']): {'direction': row['direction'], 'threshold': row['threshold']}
                for row in data.get('gates', [])
            }
        except Exception:  # noqa: BLE001 — no artifact yet, or unreadable: no gates, not an error
            _gate_cache = {}
    return _gate_cache.get((symbol, horizon))


# Volatility/magnitude-head validation (2026-08-01, capstone/results/2026-08-01-
# improvement-plan.md): full walk-forward, real per-fold tuning, per-symbol paired
# bootstrap of predicted |return| vs. a naive "training-window mean |return|"
# baseline. Only these two symbols cleared significance (p=0.0, both horizons);
# EURUSD=X and GC=F showed no edge on this target at either horizon.
# `predicted_volatility_pct` is still computed for every symbol (costs
# nothing extra at train time) but should only be *presented* as a validated
# number for the pairs below — same "don't claim more than what's shown" posture
# as the confidence gate above.
_VALIDATED_VOLATILITY_SYMBOLS = frozenset({'CL=F', 'SPY'})


def volatility_signal_validated(symbol: str) -> bool:
    """Whether `predicted_volatility_pct` has been shown (walk-forward, real
    tuning, paired bootstrap) to beat a naive baseline for this symbol, at
    either forecast horizon. EURUSD=X and GC=F return False — the field is
    still populated for them, just not validated."""
    return symbol in _VALIDATED_VOLATILITY_SYMBOLS


def write_confidence_gates(rows: list[dict]) -> str:
    """Persist gate rows (each: symbol, horizon, direction, threshold, plus
    provenance fields) to the stable path ``get_confidence_gate`` loads from."""
    from datetime import datetime, timezone

    from django.conf import settings

    payload = {'generated_at': datetime.now(timezone.utc).isoformat(), 'gates': rows}
    path = _gate_path()
    os.makedirs(settings.FORECAST_MODEL_DIR, exist_ok=True)
    with open(path, 'w', encoding='utf-8') as fh:
        json.dump(payload, fh, indent=2, default=str)
    clear_confidence_gate_cache()
    logger.info('[confidence-gate] %d pair(s) written -> %s', len(rows), path)
    return path
