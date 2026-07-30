"""Calibrate ``routing.SYMBOL_AFFINITY`` against realized returns instead of the
hand-guessed constants it ships with.

``routing.py``'s weight formula is::

    weight = sign(sentiment) x sign(symbol_affinity) x |symbol_affinity|
             x sub_category_affinity x country_risk x |asymmetric_sentiment| x intensity

Define ``exposure`` as every factor in that product *except* ``symbol_affinity``
(with affinity's own sign/magnitude folded to 1). Then ``weight == symbol_affinity x
exposure`` exactly — so a single-variable, through-the-origin OLS of realized forward
return on ``exposure``, per (category, symbol), directly estimates the signed
``symbol_affinity`` value the current formula wants: ``argmin_beta sum((return - beta *
exposure)^2) => beta = sum(exposure * return) / sum(exposure^2)``.

Must be run on events strictly before the span any backtest evaluates (``calib_end``),
or the walk-forward comparison it feeds would be leaking future information into the
routing weights it's judged on.

**Pseudo-replication:** many events land on the same trading day and route to the
same symbol with near-identical ``exposure`` (e.g. a dozen political-category stories
on one busy news day). Treating each as an independent regression sample overstates
the real sample size and lets a handful of unusual trading days dominate the fit — the
cause of an earlier calibration run flipping SPY's affinity sign. Samples are
aggregated to one row per ``(category, symbol, trading_day)`` (summed exposure, that
day's single realized return) before fitting — the true independence unit is the day,
not the event.

**Shrinkage, not a hard override switch:** even after fixing pseudo-replication, a
first version of this module found only ~120 independent trading days for even the
best-covered pairs — a walk-forward backtest showed a *full* override at that sample
size made results measurably worse (one horizon significantly so), because a
standalone OLS fit on ~120 noisy daily returns just isn't stable enough to trust
outright. Rather than an on/off ``min_days`` gate, each pair's calibrated value is now
an **empirical-Bayes-style blend** toward the existing hardcoded constant:

    shrink = stability * n_days / (n_days + PRIOR_STRENGTH_DAYS)
    final_affinity = shrink * beta_normalized + (1 - shrink) * old_affinity

``stability`` is the fraction of day-resampled bootstrap refits whose sign agrees with
the point estimate — a pair whose sign flips under resampling gets shrunk hard toward
the prior regardless of ``n_days``. This means calibration degrades gracefully as
density grows: more days -> ``shrink`` climbs toward 1 -> the fit dominates; too few
days or an unstable sign -> ``shrink`` stays near 0 -> the hand-tuned constant wins,
same as before this module existed.
"""

import logging
import os
from collections import defaultdict
from datetime import datetime, timezone

logger = logging.getLogger(__name__)

MIN_DAYS_FLOOR = 10        # below this, don't even attempt a fit — pure noise
PRIOR_STRENGTH_DAYS = 200  # shrink=0.5 at n_days=200; matches Phase D's finding that
                           # ~120 days alone wasn't trustworthy for a full override
BOOTSTRAP_N = 500
_AFFINITY_FLOOR, _AFFINITY_CEIL = 0.1, 1.0
# Ranges matched to each hardcoded table's own natural spread (routing.py):
# SUB_CATEGORY_AFFINITY runs ~0.4 (healthcare-system) to 1.0 (war/monetary-policy);
# COUNTRY_RISK runs 0.5 (default floor) to 1.0 (united states).
_SUBCAT_FLOOR, _SUBCAT_CEIL = 0.4, 1.0
_COUNTRY_RISK_FLOOR, _COUNTRY_RISK_CEIL = 0.5, 1.0


def _entry_position(df, t):
    """Index position of the first bar at/after ``t``, or None past the end of history."""
    pos = df.index.searchsorted(t, side='left')
    return pos if pos < len(df.index) else None


def _forward_return(df, pos: int, horizon: int):
    """Realized return from bar ``pos`` to ``horizon`` trading days later — same
    close-to-close convention as features.py's training labels."""
    exit_pos = pos + horizon
    if exit_pos >= len(df.index):
        return None
    entry = float(df['close'].iloc[pos])
    if entry == 0:
        return None
    exit_price = float(df['close'].iloc[exit_pos])
    return exit_price / entry - 1.0


def _event_exposure(category, location, sub_categories, avg_finbert, avg_sentiment, intensity):
    """Every factor of the weight formula except ``symbol_affinity`` — see module docstring."""
    from .routing import (
        SUB_CATEGORY_AFFINITY, _category_adjusted_sentiment, _country_risk,
        asymmetric_sentiment, select_route_sentiment,
    )

    sub_affinity = max((SUB_CATEGORY_AFFINITY.get(sc, 0.6) for sc in (sub_categories or [])), default=0.6)
    crisk = _country_risk(location)
    raw_sent = select_route_sentiment(avg_finbert, avg_sentiment)
    sent = asymmetric_sentiment(_category_adjusted_sentiment(category, raw_sent))
    sentiment_sign = 1.0 if sent >= 0 else -1.0
    sent_mag = min(abs(sent), 1.0)
    intensity_factor = 1.0 if intensity is None else 0.6 + 0.4 * max(0.0, min(intensity, 1.0))
    return sentiment_sign * sub_affinity * crisk * max(sent_mag, 0.1) * intensity_factor


def _dominant_subcat(sub_categories):
    """Which sub-category on this event actually drives ``sub_affinity`` (the
    max-affinity one, per routing.py's ``max(..., key=affinity)`` rule) — the
    grouping key ``calibrate_sub_category_affinity`` needs, since the hardcoded
    table is one scalar per sub-category label, not per (category, symbol)."""
    from .routing import SUB_CATEGORY_AFFINITY

    subs = sub_categories or []
    if not subs:
        return None
    return max(subs, key=lambda sc: SUB_CATEGORY_AFFINITY.get(sc, 0.6))


def _unsigned_event_exposure(category, location, sub_categories, avg_finbert, avg_sentiment,
                             intensity, exclude: str, dominant_sub=None):
    """Every factor of the weight formula except ``symbol_affinity`` AND
    whichever of {'sub_category', 'country_risk'} is named in ``exclude`` — used
    by calibrate_sub_category_affinity/calibrate_country_risk, which fit that
    excluded factor instead. Returns (exposure_rest, sentiment_sign) — the sign
    is needed by the caller to pre-sign the realized return the same way
    ``route_event_to_weighted_symbols`` signs its weight, since sub-category and
    country-risk are unsigned magnitude multipliers, not sign-carrying like
    symbol_affinity."""
    from .routing import (
        SUB_CATEGORY_AFFINITY, _category_adjusted_sentiment, _country_risk,
        asymmetric_sentiment, select_route_sentiment,
    )

    if exclude == 'sub_category':
        sub_affinity = 1.0
    else:
        subs = sub_categories or []
        sub_affinity = SUB_CATEGORY_AFFINITY.get(dominant_sub, 0.6) if dominant_sub else max(
            (SUB_CATEGORY_AFFINITY.get(sc, 0.6) for sc in subs), default=0.6,
        )
    crisk = 1.0 if exclude == 'country_risk' else _country_risk(location)
    raw_sent = select_route_sentiment(avg_finbert, avg_sentiment)
    sent = asymmetric_sentiment(_category_adjusted_sentiment(category, raw_sent))
    sentiment_sign = 1.0 if sent >= 0 else -1.0
    sent_mag = min(abs(sent), 1.0)
    intensity_factor = 1.0 if intensity is None else 0.6 + 0.4 * max(0.0, min(intensity, 1.0))
    return sub_affinity * crisk * max(sent_mag, 0.1) * intensity_factor, sentiment_sign


def _bootstrap_beta_stability(X, y, n_boot: int = BOOTSTRAP_N, seed: int = 0) -> float:
    """Fraction of day-resampled bootstrap refits whose sign agrees with the
    point-estimate beta's sign — a pair whose sign flips under resampling is
    exactly the kind of unstable fit shrinkage should discount hardest."""
    import numpy as np

    n = len(X)
    denom = float(np.dot(X, X))
    if denom < 1e-9:
        return 0.0
    point_sign = 1 if np.dot(X, y) / denom >= 0 else -1

    rng = np.random.default_rng(seed)
    agree = 0
    counted = 0
    for _ in range(n_boot):
        idx = rng.integers(0, n, n)
        Xb, yb = X[idx], y[idx]
        db = float(np.dot(Xb, Xb))
        if db < 1e-9:
            continue
        b = float(np.dot(Xb, yb) / db)
        counted += 1
        if (1 if b >= 0 else -1) == point_sign:
            agree += 1
    return (agree / counted) if counted else 0.0


def calibrate_symbol_affinity(calib_end: datetime, horizon: int = 1,
                              min_days: int = MIN_DAYS_FLOOR) -> tuple[dict, list[dict]]:
    """Fit ``symbol_affinity`` per (category, symbol) from events strictly before
    ``calib_end``, aggregated to one sample per (category, symbol, trading_day) —
    see module docstring on pseudo-replication. Each pair's final value is a
    shrinkage blend toward the existing hardcoded constant, weighted by sample size
    and bootstrap sign-stability — see module docstring. Returns (``{(category,
    symbol): affinity}`` for every pair with >= ``min_days`` (even a heavily-shrunk
    one — the dict always has an entry so the artifact is a complete, auditable
    panel), diagnostics rows).
    """
    import numpy as np
    from core.models import Event

    from .features import _load_bars, to_utc_ts
    from .routing import SYMBOL_AFFINITY, _DEFAULT_SYMBOL_AFFINITY, get_panel_symbols, route_event_to_symbols

    panel = get_panel_symbols()
    bars = _load_bars(panel)

    calib_end = calib_end if calib_end.tzinfo else calib_end.replace(tzinfo=timezone.utc)
    events = Event.objects.filter(latest_article_at__lt=calib_end).values(
        'category', 'location_name', 'topic_slugs', 'sub_categories',
        'avg_finbert_sentiment', 'avg_sentiment', 'avg_intensity', 'latest_article_at',
    )

    # One row per (category, symbol, entry trading day): summed same-day exposure
    # paired with that day's single realized forward return (identical for every
    # event sharing the day/symbol, since return only depends on entry position).
    daily: dict[tuple[str, str, object], dict] = {}
    for e in events:
        category = e['category'] or 'general'
        symbols = route_event_to_symbols(
            category, e['location_name'] or '', e['topic_slugs'] or [], e['sub_categories'] or [],
        )
        if not symbols:
            continue
        exposure = _event_exposure(
            category, e['location_name'] or '', e['sub_categories'],
            e['avg_finbert_sentiment'], e['avg_sentiment'], e['avg_intensity'],
        )
        t = to_utc_ts(e['latest_article_at'])
        for sym in symbols:
            df = bars.get(sym)
            if df is None:
                continue
            pos = _entry_position(df, t)
            if pos is None:
                continue
            ret = _forward_return(df, pos, horizon)
            if ret is None:
                continue
            key = (category, sym, df.index[pos])
            rec = daily.setdefault(key, {'exposure': 0.0, 'ret': ret, 'n_events': 0})
            rec['exposure'] += exposure
            rec['n_events'] += 1

    samples: dict[tuple[str, str], list[tuple[float, float]]] = defaultdict(list)
    event_counts: dict[tuple[str, str], int] = defaultdict(int)
    for (category, sym, _day), rec in daily.items():
        samples[(category, sym)].append((rec['exposure'], rec['ret']))
        event_counts[(category, sym)] += rec['n_events']

    raw_beta: dict[tuple[str, str], float] = {}
    stability: dict[tuple[str, str], float] = {}
    diagnostics: list[dict] = []
    for (category, sym), pts in samples.items():
        old_affinity = SYMBOL_AFFINITY.get((category, sym), _DEFAULT_SYMBOL_AFFINITY)
        row = {
            'category': category, 'symbol': sym, 'n_days': len(pts),
            'n_events': event_counts[(category, sym)], 'old_affinity': old_affinity,
        }
        if len(pts) < min_days:
            row['note'] = f'below min_days floor ({min_days}) — kept hardcoded value'
            diagnostics.append(row)
            continue
        X = np.array([p[0] for p in pts])
        y = np.array([p[1] for p in pts])
        denom = float(np.dot(X, X))
        if denom < 1e-9:
            row['note'] = 'zero-variance exposure — kept hardcoded value'
            diagnostics.append(row)
            continue
        beta = float(np.dot(X, y) / denom)
        raw_beta[(category, sym)] = beta
        stability[(category, sym)] = _bootstrap_beta_stability(X, y)
        row['beta_raw'] = round(beta, 6)
        row['stability'] = round(stability[(category, sym)], 3)
        diagnostics.append(row)

    if not raw_beta:
        return {}, diagnostics

    # Normalize |beta| across every fitted pair into the same [0.1, 1.0] range the
    # hardcoded SYMBOL_AFFINITY constants use, preserving sign — this is the value
    # shrinkage blends *toward*, not the final value itself.
    mags = [abs(v) for v in raw_beta.values()]
    lo, hi = min(mags), max(mags)

    def _normalize(v: float) -> float:
        if hi <= lo:
            return _AFFINITY_CEIL if v >= 0 else -_AFFINITY_CEIL
        scaled = _AFFINITY_FLOOR + (_AFFINITY_CEIL - _AFFINITY_FLOOR) * (abs(v) - lo) / (hi - lo)
        return scaled if v >= 0 else -scaled

    calibrated: dict[tuple[str, str], float] = {}
    for key, beta in raw_beta.items():
        n_days = len(samples[key])
        shrink = stability[key] * (n_days / (n_days + PRIOR_STRENGTH_DAYS))
        normalized = _normalize(beta)
        old_affinity = SYMBOL_AFFINITY.get(key, _DEFAULT_SYMBOL_AFFINITY)
        blended = shrink * normalized + (1 - shrink) * old_affinity
        calibrated[key] = round(blended, 4)

    for row in diagnostics:
        key = (row['category'], row['symbol'])
        if key in calibrated:
            n_days = len(samples[key])
            row['shrink'] = round(stability[key] * (n_days / (n_days + PRIOR_STRENGTH_DAYS)), 3)
            row['beta_normalized'] = round(_normalize(raw_beta[key]), 4)
            row['new_affinity'] = calibrated[key]

    return calibrated, diagnostics


def _fit_shrunk(samples: dict, old_values: dict, default_old: float, floor: float, ceil: float):
    """Shared normalize+shrink step for the two unsigned factors below
    (calibrate_sub_category_affinity/calibrate_country_risk) — betas here are
    always positive by construction (the caller pre-signs the return), so
    normalization is a plain min-max scale into [floor, ceil], unlike
    calibrate_symbol_affinity's signed version which this deliberately doesn't
    share code with, to keep the sign-preserving logic there easy to audit on
    its own. Returns (calibrated: {key: value}, shrink: {key: float})."""
    import numpy as np

    raw_beta, stability = {}, {}
    for key, pts in samples.items():
        X = np.array([p[0] for p in pts])
        y = np.array([p[1] for p in pts])
        denom = float(np.dot(X, X))
        if denom < 1e-9:
            continue
        raw_beta[key] = float(np.dot(X, y) / denom)
        stability[key] = _bootstrap_beta_stability(X, y)

    if not raw_beta:
        return {}, {}

    mags = [abs(v) for v in raw_beta.values()]
    lo, hi = min(mags), max(mags)

    def _normalize(v: float) -> float:
        if hi <= lo:
            return ceil
        return floor + (ceil - floor) * (abs(v) - lo) / (hi - lo)

    calibrated, shrink_map = {}, {}
    for key, beta in raw_beta.items():
        n = len(samples[key])
        shrink = stability[key] * (n / (n + PRIOR_STRENGTH_DAYS))
        old = old_values.get(key, default_old)
        calibrated[key] = round(shrink * _normalize(beta) + (1 - shrink) * old, 4)
        shrink_map[key] = round(shrink, 3)
    return calibrated, shrink_map


def calibrate_sub_category_affinity(calib_end: datetime, horizon: int = 1,
                                    min_days: int = MIN_DAYS_FLOOR) -> tuple[dict, list[dict]]:
    """Fit ``SUB_CATEGORY_AFFINITY`` (one scalar per sub-category, shared across
    every category/symbol) against realized returns — same OLS-through-origin +
    empirical-Bayes shrinkage idea as ``calibrate_symbol_affinity``, but the
    factor being fit is unsigned (a pure magnitude multiplier), so the realized
    return is pre-signed by every OTHER sign-determining factor
    (sentiment x symbol-affinity polarity) before the fit — see
    ``_unsigned_event_exposure``. Grouped by (dominant sub-category, symbol,
    trading day) to avoid the same pseudo-replication ``calibrate_symbol_affinity``
    guards against, then pooled per sub-category across every symbol it ever
    routes through (unlike symbol_affinity, this is not a per-symbol table)."""
    import numpy as np
    from core.models import Event

    from .features import _load_bars, to_utc_ts
    from .routing import (
        SUB_CATEGORY_AFFINITY, SYMBOL_AFFINITY, _DEFAULT_SYMBOL_AFFINITY,
        get_panel_symbols, route_event_to_symbols,
    )

    panel = get_panel_symbols()
    bars = _load_bars(panel)
    calib_end = calib_end if calib_end.tzinfo else calib_end.replace(tzinfo=timezone.utc)
    events = Event.objects.filter(latest_article_at__lt=calib_end).values(
        'category', 'location_name', 'topic_slugs', 'sub_categories',
        'avg_finbert_sentiment', 'avg_sentiment', 'avg_intensity', 'latest_article_at',
    )

    daily: dict[tuple[str, str, object], dict] = {}
    for e in events:
        subs = e['sub_categories'] or []
        dom = _dominant_subcat(subs)
        if dom is None:
            continue
        category = e['category'] or 'general'
        symbols = route_event_to_symbols(
            category, e['location_name'] or '', e['topic_slugs'] or [], e['sub_categories'] or [],
        )
        if not symbols:
            continue
        exposure_rest, sign = _unsigned_event_exposure(
            category, e['location_name'] or '', subs, e['avg_finbert_sentiment'],
            e['avg_sentiment'], e['avg_intensity'], exclude='sub_category', dominant_sub=dom,
        )
        t = to_utc_ts(e['latest_article_at'])
        for sym in symbols:
            df = bars.get(sym)
            if df is None:
                continue
            pos = _entry_position(df, t)
            if pos is None:
                continue
            ret = _forward_return(df, pos, horizon)
            if ret is None:
                continue
            affinity = SYMBOL_AFFINITY.get((category, sym), _DEFAULT_SYMBOL_AFFINITY)
            polarity = 1.0 if affinity >= 0 else -1.0
            signed_ret = ret * sign * polarity
            key = (dom, sym, df.index[pos])
            rec = daily.setdefault(key, {'exposure': 0.0, 'ret': signed_ret, 'n_events': 0})
            rec['exposure'] += exposure_rest
            rec['n_events'] += 1

    samples: dict[str, list[tuple[float, float]]] = defaultdict(list)
    event_counts: dict[str, int] = defaultdict(int)
    for (dom, _sym, _day), rec in daily.items():
        samples[dom].append((rec['exposure'], rec['ret']))
        event_counts[dom] += rec['n_events']

    diagnostics: list[dict] = []
    fit_samples: dict[str, list[tuple[float, float]]] = {}
    for dom, pts in samples.items():
        old_affinity = SUB_CATEGORY_AFFINITY.get(dom, 0.6)
        if len(pts) < min_days:
            diagnostics.append({
                'sub_category': dom, 'n_days': len(pts), 'n_events': event_counts[dom],
                'old_affinity': old_affinity, 'note': f'below min_days floor ({min_days}) — kept hardcoded value',
            })
            continue
        fit_samples[dom] = pts

    old_values = {dom: SUB_CATEGORY_AFFINITY.get(dom, 0.6) for dom in fit_samples}
    calibrated, shrink_map = _fit_shrunk(fit_samples, old_values, 0.6, _SUBCAT_FLOOR, _SUBCAT_CEIL)

    for dom, pts in fit_samples.items():
        row = {
            'sub_category': dom, 'n_days': len(pts), 'n_events': event_counts[dom],
            'old_affinity': SUB_CATEGORY_AFFINITY.get(dom, 0.6),
        }
        if dom in calibrated:
            row['shrink'] = shrink_map[dom]
            row['new_affinity'] = calibrated[dom]
        else:
            row['note'] = 'zero-variance exposure — kept hardcoded value'
        diagnostics.append(row)

    return calibrated, diagnostics


def calibrate_country_risk(calib_end: datetime, horizon: int = 1,
                           min_days: int = MIN_DAYS_FLOOR) -> tuple[dict, list[dict]]:
    """Fit ``COUNTRY_RISK`` (one scalar per country, shared across every category/
    symbol) against realized returns — same approach as
    ``calibrate_sub_category_affinity`` above, grouped by (matched country key,
    symbol, trading day) via ``routing._matched_country_key`` — the same
    word-boundary match the served router uses, so calibration groups events
    exactly the way they'd actually be routed, not a re-derived location string."""
    from core.models import Event

    from .features import _load_bars, to_utc_ts
    from .routing import (
        COUNTRY_RISK, SYMBOL_AFFINITY, _DEFAULT_SYMBOL_AFFINITY,
        _matched_country_key, get_panel_symbols, route_event_to_symbols,
    )

    panel = get_panel_symbols()
    bars = _load_bars(panel)
    calib_end = calib_end if calib_end.tzinfo else calib_end.replace(tzinfo=timezone.utc)
    events = Event.objects.filter(latest_article_at__lt=calib_end).values(
        'category', 'location_name', 'topic_slugs', 'sub_categories',
        'avg_finbert_sentiment', 'avg_sentiment', 'avg_intensity', 'latest_article_at',
    )

    daily: dict[tuple[str, str, object], dict] = {}
    for e in events:
        location = e['location_name'] or ''
        key_country = _matched_country_key(location)
        if key_country is None:
            continue
        category = e['category'] or 'general'
        symbols = route_event_to_symbols(category, location, e['topic_slugs'] or [], e['sub_categories'] or [])
        if not symbols:
            continue
        exposure_rest, sign = _unsigned_event_exposure(
            category, location, e['sub_categories'], e['avg_finbert_sentiment'],
            e['avg_sentiment'], e['avg_intensity'], exclude='country_risk',
        )
        t = to_utc_ts(e['latest_article_at'])
        for sym in symbols:
            df = bars.get(sym)
            if df is None:
                continue
            pos = _entry_position(df, t)
            if pos is None:
                continue
            ret = _forward_return(df, pos, horizon)
            if ret is None:
                continue
            affinity = SYMBOL_AFFINITY.get((category, sym), _DEFAULT_SYMBOL_AFFINITY)
            polarity = 1.0 if affinity >= 0 else -1.0
            signed_ret = ret * sign * polarity
            key = (key_country, sym, df.index[pos])
            rec = daily.setdefault(key, {'exposure': 0.0, 'ret': signed_ret, 'n_events': 0})
            rec['exposure'] += exposure_rest
            rec['n_events'] += 1

    samples: dict[str, list[tuple[float, float]]] = defaultdict(list)
    event_counts: dict[str, int] = defaultdict(int)
    for (country, _sym, _day), rec in daily.items():
        samples[country].append((rec['exposure'], rec['ret']))
        event_counts[country] += rec['n_events']

    diagnostics: list[dict] = []
    fit_samples: dict[str, list[tuple[float, float]]] = {}
    for country, pts in samples.items():
        old_risk = COUNTRY_RISK.get(country, 0.5)
        if len(pts) < min_days:
            diagnostics.append({
                'country': country, 'n_days': len(pts), 'n_events': event_counts[country],
                'old_risk': old_risk, 'note': f'below min_days floor ({min_days}) — kept hardcoded value',
            })
            continue
        fit_samples[country] = pts

    old_values = {c: COUNTRY_RISK.get(c, 0.5) for c in fit_samples}
    calibrated, shrink_map = _fit_shrunk(fit_samples, old_values, 0.5, _COUNTRY_RISK_FLOOR, _COUNTRY_RISK_CEIL)

    for country, pts in fit_samples.items():
        row = {
            'country': country, 'n_days': len(pts), 'n_events': event_counts[country],
            'old_risk': COUNTRY_RISK.get(country, 0.5),
        }
        if country in calibrated:
            row['shrink'] = shrink_map[country]
            row['new_risk'] = calibrated[country]
        else:
            row['note'] = 'zero-variance exposure — kept hardcoded value'
        diagnostics.append(row)

    return calibrated, diagnostics


def _read_weights_file() -> dict:
    from django.conf import settings

    path = os.path.join(settings.FORECAST_MODEL_DIR, 'routing_weights.json')
    try:
        import json
        with open(path, encoding='utf-8') as fh:
            return json.load(fh)
    except Exception:  # noqa: BLE001 — no artifact yet, or unreadable
        return {}


def write_calibrated_weights(calibrated: dict[tuple[str, str], float], calib_end: datetime,
                             horizon: int, diagnostics: list[dict]) -> str:
    """Persist calibrated symbol_affinity weights to the stable path ``routing.py``
    loads from (``FORECAST_MODEL_DIR/routing_weights.json`` — same directory
    model.py's per-symbol joblib artifacts live in) plus a timestamped copy under
    ``results/routing_calibration/`` via the shared ``write_report`` pattern.
    Merges into whatever the file already has (sub_category/country_risk
    sections, if calibrated separately) rather than clobbering them."""
    from django.conf import settings

    from services.utils import write_report

    payload = _read_weights_file()
    payload.update({
        'generated_at': datetime.now(timezone.utc).isoformat(),
        'calib_end': calib_end.isoformat(),
        'horizon': horizon,
        'weights': [
            {'category': cat, 'symbol': sym, 'affinity': affinity}
            for (cat, sym), affinity in calibrated.items()
        ],
        'diagnostics': diagnostics,
    })

    stable_path = os.path.join(settings.FORECAST_MODEL_DIR, 'routing_weights.json')
    os.makedirs(settings.FORECAST_MODEL_DIR, exist_ok=True)
    import json
    with open(stable_path, 'w', encoding='utf-8') as fh:
        json.dump(payload, fh, indent=2, default=str)

    write_report('routing_calibration', f'{payload["generated_at"].replace(":", "")}.json', payload)

    from .routing import clear_calibrated_affinity_cache
    clear_calibrated_affinity_cache()

    logger.info('[routing-calibration] wrote %d calibrated symbol_affinity pair(s) -> %s', len(calibrated), stable_path)
    return stable_path


def write_calibrated_subcat_weights(calibrated: dict[str, float], calib_end: datetime,
                                    horizon: int, diagnostics: list[dict]) -> str:
    """Same merge-write idiom as ``write_calibrated_weights``, for the
    sub_category_weights section."""
    from django.conf import settings

    from services.utils import write_report

    payload = _read_weights_file()
    payload.update({
        'generated_at': datetime.now(timezone.utc).isoformat(),
        'calib_end': calib_end.isoformat(),
        'horizon': horizon,
        'sub_category_weights': [
            {'sub_category': sc, 'affinity': affinity} for sc, affinity in calibrated.items()
        ],
        'sub_category_diagnostics': diagnostics,
    })

    stable_path = os.path.join(settings.FORECAST_MODEL_DIR, 'routing_weights.json')
    os.makedirs(settings.FORECAST_MODEL_DIR, exist_ok=True)
    import json
    with open(stable_path, 'w', encoding='utf-8') as fh:
        json.dump(payload, fh, indent=2, default=str)

    write_report('routing_calibration_subcat', f'{payload["generated_at"].replace(":", "")}.json', payload)

    from .routing import clear_calibrated_subcat_cache
    clear_calibrated_subcat_cache()

    logger.info('[routing-calibration] wrote %d calibrated sub_category pair(s) -> %s', len(calibrated), stable_path)
    return stable_path


def write_calibrated_country_risk_weights(calibrated: dict[str, float], calib_end: datetime,
                                          horizon: int, diagnostics: list[dict]) -> str:
    """Same merge-write idiom as ``write_calibrated_weights``, for the
    country_risk_weights section."""
    from django.conf import settings

    from services.utils import write_report

    payload = _read_weights_file()
    payload.update({
        'generated_at': datetime.now(timezone.utc).isoformat(),
        'calib_end': calib_end.isoformat(),
        'horizon': horizon,
        'country_risk_weights': [
            {'country': c, 'risk': risk} for c, risk in calibrated.items()
        ],
        'country_risk_diagnostics': diagnostics,
    })

    stable_path = os.path.join(settings.FORECAST_MODEL_DIR, 'routing_weights.json')
    os.makedirs(settings.FORECAST_MODEL_DIR, exist_ok=True)
    import json
    with open(stable_path, 'w', encoding='utf-8') as fh:
        json.dump(payload, fh, indent=2, default=str)

    write_report('routing_calibration_country_risk', f'{payload["generated_at"].replace(":", "")}.json', payload)

    from .routing import clear_calibrated_country_risk_cache
    clear_calibrated_country_risk_cache()

    logger.info('[routing-calibration] wrote %d calibrated country_risk pair(s) -> %s', len(calibrated), stable_path)
    return stable_path
