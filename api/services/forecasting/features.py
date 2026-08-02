"""Leak-free, as-of feature engineering for the forecasting layer.

One row per (symbol, date). **No data dated after `t` may enter the row**: price features use
``PriceBar.date <= t``; event features use ``Event.latest_article_at <= t``. The label (training
only) is the realized return between two real price nodes, ``close@t -> close@t+horizon`` — that
is the supervised truth, computed from future data on purpose (not leakage).

Pure helpers; pandas/numpy are imported lazily so importing this module never hard-fails.
"""

import bisect
import logging
from datetime import timedelta

from .routing import get_panel_symbols

logger = logging.getLogger(__name__)

EVENT_WINDOWS = (1, 7)              # days — collapsed from (1, 3, 7): sum/cnt/maxabs at
                                     # 1d/3d/7d correlate 0.92-0.98 with each other on real
                                     # data, so the 3d window added dimensionality without a
                                     # distinct signal, diluting split-importance across
                                     # near-duplicate columns on ~400-row-per-symbol datasets
SENT_WINDOW = 3                    # days for sentiment aggregation
SENT_LONG_WINDOW = 14               # days — long baseline for a sentiment-momentum feature
                                     # (short-window mean minus this), a RavenPack-style trend/
                                     # inflection signal rather than a flat window mean.
CATEGORIES = ('conflict', 'economic', 'political', 'disaster', 'health')
# Cross-asset regime/conditioning symbols — NOT panel/forecast targets, just extra
# as-of price context every symbol's model gets (e.g. SPY's model currently never
# sees VIX; GC=F/EURUSD=X never see the dollar index or yields). Safe against a
# symbol appearing in both sets (macro features would just duplicate its own price
# features) since the current panel (CL=F/GC=F/SPY/EURUSD=X) doesn't overlap these.
MACRO_SYMBOLS = ('^VIX', 'DX-Y.NYB', '^TNX')
_MACRO_COL_PREFIX = {'^VIX': 'vix', 'DX-Y.NYB': 'dxy', '^TNX': 'tnx'}
MIN_HISTORY = 25                   # bars required before a row is usable
META_COLS = ('symbol', 'date', 'close')
_EVENT_LOOKBACK_DAYS = max(max(EVENT_WINDOWS), SENT_LONG_WINDOW)  # query/slice padding —
                                     # must cover the widest window any event feature reads


def to_utc_ts(value):
    """Coerce a datetime/str to a UTC pandas Timestamp (tz-aware or naive both OK)."""
    import pandas as pd
    ts = pd.Timestamp(value)
    return ts.tz_localize('UTC') if ts.tzinfo is None else ts.tz_convert('UTC')


# ── data loading ──────────────────────────────────────────────────────────────

def _load_bars(symbols):
    import pandas as pd
    from core.models import PriceBar

    # Single query for all symbols instead of N round-trips.
    all_rows = list(
        PriceBar.objects.filter(symbol__in=symbols, interval='1d')
        .order_by('symbol', 'date').values('symbol', 'date', 'close', 'volume')
    )
    grouped: dict[str, list] = {}
    for row in all_rows:
        grouped.setdefault(row['symbol'], []).append(row)

    out = {}
    for sym in symbols:
        rows = grouped.get(sym, [])
        if len(rows) < MIN_HISTORY:
            continue
        df = pd.DataFrame(rows)
        df['date'] = pd.to_datetime(df['date'], utc=True)
        df = df.dropna(subset=['close']).drop_duplicates('date').set_index('date').sort_index()
        out[sym] = df
    return out


def _load_events(start, end, router=None, min_weight=0.0):
    """Return events sorted by latest_article_at; each as a light dict.

    ``router`` (optional 'llm'/'rules') filters by ``Event.router_source`` — used by the
    backtest to compare rule-routed vs LLM-routed event features. ``min_weight`` drops
    per-symbol routed weights with |weight| below the threshold (the event itself is kept
    if any of its other symbol weights still clear it) — a grid test over this threshold
    found routing confidence correlates with direction accuracy on realized hits (0.51 at
    no filter -> 0.56 at |weight|>=0.3, `.claude/jobs/24b50bbb/tmp/routing_grid.py`), so a
    "high-confidence only" events arm is a real, data-driven option, not just noise removal.
    """
    from core.models import Event

    qs = Event.objects.filter(latest_article_at__gte=start, latest_article_at__lte=end)
    if router:
        qs = qs.filter(router_source=router)
    events = []
    for e in qs.order_by('latest_article_at').values(
        'latest_article_at', 'affected_indicators', 'avg_finbert_sentiment',
        'avg_sentiment', 'avg_intensity', 'category', 'topic_slugs',
    ):
        weights = {}
        for ind in (e['affected_indicators'] or []):
            sym = ind.get('symbol')
            if sym:
                try:
                    w = float(ind.get('weight') or 0.0)
                except (TypeError, ValueError):
                    continue
                if abs(w) >= min_weight:
                    weights[sym] = w
        events.append({
            't': to_utc_ts(e['latest_article_at']),
            'w': weights,
            'finbert': e['avg_finbert_sentiment'],
            'sentiment': e['avg_sentiment'],
            'intensity': e['avg_intensity'],
            'category': e['category'],
            'topics': set(e['topic_slugs'] or []),
        })
    ts = [e['t'] for e in events]
    return events, ts


# ── feature computation ─────────────────────────────────────────────────────────

def _calendar_features(t):
    """Cyclical day-of-week / month-of-year encoding — sin/cos so e.g. Friday and
    Monday (or December and January) are close in feature space instead of a raw
    integer treating them as maximally far apart. Pure function of the timestamp,
    so this can never leak future information. FOMC/CPI-release-proximity was
    considered but dropped: it needs an accurate, maintained calendar of future
    meeting dates to be trustworthy, which this repo has no source of truth for."""
    import numpy as np

    dow = t.dayofweek  # 0=Mon..4=Fri for trading days
    month = t.month
    return {
        'dow_sin': float(np.sin(2 * np.pi * dow / 5)),
        'dow_cos': float(np.cos(2 * np.pi * dow / 5)),
        'month_sin': float(np.sin(2 * np.pi * (month - 1) / 12)),
        'month_cos': float(np.cos(2 * np.pi * (month - 1) / 12)),
    }


def _rsi(series, period=14):
    diff = series.diff().dropna()
    if len(diff) < period:
        return 50.0
    gain = diff.clip(lower=0).tail(period).mean()
    loss = (-diff.clip(upper=0)).tail(period).mean()
    if loss == 0:
        return 100.0
    rs = gain / loss
    return float(100 - 100 / (1 + rs))


def _price_features(close, volume, t):
    import numpy as np
    s = close.loc[:t]
    if len(s) < MIN_HISTORY:
        return None
    logret = np.log(s).diff()

    def ret(n):
        return float(s.iloc[-1] / s.iloc[-1 - n] - 1) if len(s) > n else 0.0

    sma20 = float(s.tail(20).mean())
    feat = {
        'ret_1d': ret(1), 'ret_5d': ret(5), 'ret_20d': ret(20),
        'vol_20d': float(logret.tail(20).std() or 0.0),
        'mom_sma20': (float(s.iloc[-1] / sma20 - 1) if sma20 else 0.0),
        'rsi_14': _rsi(s, 14) / 100.0,
    }
    v = volume.loc[:t].dropna().tail(20)
    if len(v) > 2 and v.std():
        feat['vol_z'] = float((v.iloc[-1] - v.mean()) / v.std())
    else:
        feat['vol_z'] = 0.0
    return feat


def _event_features(window_events, symbol, t):
    """Aggregate routed events (already pre-sliced to last max(EVENT_WINDOWS) days).

    ``evw_cnt``/``evw_sum`` are raw counts — 3 events touching this symbol means
    something different on a quiet news day vs. a day with a hundred events routed
    across the whole panel. ``evw_share_{w}d`` normalizes count by total routed-event
    volume in the same window (all symbols, all categories) — this symbol's share of
    attention, not an absolute count that drifts with overall news volume.
    """
    feat = {}
    for w in EVENT_WINDOWS:
        feat[f'evw_sum_{w}d'] = 0.0
        feat[f'evw_cnt_{w}d'] = 0.0
        feat[f'evw_maxabs_{w}d'] = 0.0
    fb_vals, sent_vals = [], []
    fb_vals_long, sent_vals_long = [], []
    intensity_weighted_sent = 0.0
    cat_cnt = {c: 0.0 for c in CATEGORIES}
    total_cnt = {w: 0.0 for w in EVENT_WINDOWS}

    for e in window_events:
        weight = e['w'].get(symbol)
        # Clamp to ≥ 0: sub-second rounding or clock skew can yield a tiny
        # negative value, which would flip the exp() decay into amplification.
        age_days = max(0.0, (t - e['t']).total_seconds() / 86400.0)
        touches = weight is not None and weight != 0.0
        for w in EVENT_WINDOWS:
            if age_days <= w:
                total_cnt[w] += 1.0
        if touches:
            for w in EVENT_WINDOWS:
                if age_days <= w:
                    feat[f'evw_sum_{w}d'] += weight
                    feat[f'evw_cnt_{w}d'] += 1.0
                    feat[f'evw_maxabs_{w}d'] = max(feat[f'evw_maxabs_{w}d'], abs(weight))
            if age_days <= SENT_WINDOW:
                if e['finbert'] is not None:
                    fb_vals.append(e['finbert'])
                if e['sentiment'] is not None:
                    sent_vals.append(e['sentiment'])
                if e['category'] in cat_cnt:
                    cat_cnt[e['category']] += 1.0
                if e['finbert'] is not None and e.get('intensity') is not None:
                    intensity_weighted_sent += e['intensity'] * e['finbert']
            if age_days <= SENT_LONG_WINDOW:
                if e['finbert'] is not None:
                    fb_vals_long.append(e['finbert'])
                if e['sentiment'] is not None:
                    sent_vals_long.append(e['sentiment'])

    for w in EVENT_WINDOWS:
        feat[f'evw_share_{w}d'] = feat[f'evw_cnt_{w}d'] / total_cnt[w] if total_cnt[w] else 0.0

    fb_mean = (sum(fb_vals) / len(fb_vals)) if fb_vals else 0.0
    sent_mean = (sum(sent_vals) / len(sent_vals)) if sent_vals else 0.0
    fb_mean_long = (sum(fb_vals_long) / len(fb_vals_long)) if fb_vals_long else 0.0
    sent_mean_long = (sum(sent_vals_long) / len(sent_vals_long)) if sent_vals_long else 0.0

    feat['news_finbert_mean'] = fb_mean
    feat['news_finbert_min'] = min(fb_vals) if fb_vals else 0.0
    feat['news_sentiment_mean'] = sent_mean
    # RavenPack-style momentum/inflection signal: short-window mean minus long-window
    # mean, rather than a flat window mean alone. Falls back to 0 (no momentum reading)
    # when the long window has no coverage, instead of collapsing to the short mean —
    # a single fresh event with an empty 14d baseline shouldn't register as a huge swing.
    feat['news_sent_mom_finbert'] = (fb_mean - fb_mean_long) if fb_vals_long else 0.0
    feat['news_sent_mom_vader'] = (sent_mean - sent_mean_long) if sent_vals_long else 0.0
    # Intensity-weighted sentiment sum (not mean) — a few high-intensity events
    # register more than many low-intensity ones, unlike news_finbert_mean/_min.
    feat['news_intensity_weighted_sent'] = intensity_weighted_sent
    for c in CATEGORIES:
        feat[f'cat_{c}'] = cat_cnt[c]
    return feat


def _zero_event_features():
    """All event features set to 0 — for the price-only ablation arm."""
    feat = {}
    for w in EVENT_WINDOWS:
        feat[f'evw_sum_{w}d'] = feat[f'evw_cnt_{w}d'] = feat[f'evw_maxabs_{w}d'] = feat[f'evw_share_{w}d'] = 0.0
    feat['news_finbert_mean'] = feat['news_finbert_min'] = feat['news_sentiment_mean'] = 0.0
    feat['news_sent_mom_finbert'] = feat['news_sent_mom_vader'] = 0.0
    feat['news_intensity_weighted_sent'] = 0.0
    for c in CATEGORIES:
        feat[f'cat_{c}'] = 0.0
    return feat


def _load_macro_bars():
    """VIX/DXY/10Y-yield bars for cross-asset conditioning — see MACRO_SYMBOLS.
    Reuses ``_load_bars`` (same MIN_HISTORY gate); a series with too little
    local history simply contributes zero-valued columns via ``_zero_macro_features``."""
    return _load_bars(list(MACRO_SYMBOLS))


def _macro_features(macro_bars, t):
    """Level + 1d return for each macro series, lagged ONE EXTRA bar (``t-1``,
    not ``t``) versus how the symbol's own price features use ``t`` — a deliberate
    safety margin beyond the codebase's normal as-of convention. Verified empirically
    (`.claude/jobs/24b50bbb/tmp/leak_check.py`, 2026-07-30): using the same-day (``t``)
    DX-Y.NYB/^TNX close pushed EURUSD=X price-only ROC-AUC to 0.657 — a THESIS.md
    §12.2 red-flag magnitude — which collapsed to 0.480 (chance, same as no macro
    features at all) under this one-bar lag. DX-Y.NYB is mechanically derived from
    EUR/USD itself, and different yfinance tickers don't necessarily share an
    identical daily bar cutoff, so a same-day cross-symbol join risks a same-day
    look-ahead that a same-symbol join (price_features' own ``s.loc[:t]``) doesn't
    have. Cross-asset features here are still an open lead worth reusing later, but
    only under this stricter lag."""
    feat = {}
    for sym in MACRO_SYMBOLS:
        prefix = _MACRO_COL_PREFIX[sym]
        df = macro_bars.get(sym)
        s = df['close'].loc[:t] if df is not None else None
        if s is None or len(s) < 3:
            feat[f'{prefix}_level'] = 0.0
            feat[f'{prefix}_ret_1d'] = 0.0
            continue
        feat[f'{prefix}_level'] = float(s.iloc[-2])
        feat[f'{prefix}_ret_1d'] = float(s.iloc[-2] / s.iloc[-3] - 1.0) if s.iloc[-3] else 0.0
    return feat


def _zero_macro_features():
    feat = {}
    for sym in MACRO_SYMBOLS:
        prefix = _MACRO_COL_PREFIX[sym]
        feat[f'{prefix}_level'] = feat[f'{prefix}_ret_1d'] = 0.0
    return feat


def _symbol_onehot(symbol):
    return {f'sym_{s}': (1.0 if s == symbol else 0.0) for s in get_panel_symbols()}


# ── frame builders ──────────────────────────────────────────────────────────────

def build_training_frame(symbols=None, start=None, end=None, horizons=(1, 5),
                         include_events=True, router=None, min_event_weight=0.0):
    """Return a pandas DataFrame: one row per (symbol, date) with features + labels.

    Labels per horizon h: ``y_ret_{h}`` (realized return) and ``y_dir_{h}`` (1=up, 0=down).
    ``min_event_weight`` — see ``_load_events``: drops low-confidence routed weights so
    only events the router is confident about feed the event features.
    """
    import pandas as pd

    symbols = list(symbols or get_panel_symbols())
    bars = _load_bars(symbols)
    if not bars:
        return pd.DataFrame()

    macro_bars = _load_macro_bars()

    # Event window covers the whole frame; pad the load start by the max window.
    ev_start = start - timedelta(days=_EVENT_LOOKBACK_DAYS + 1) if start else None
    events, ev_ts = ([], [])
    if include_events:
        # Use the union span of all bars if no explicit start/end.
        lo = ev_start or min(df.index.min() for df in bars.values()).to_pydatetime()
        hi = end or max(df.index.max() for df in bars.values()).to_pydatetime()
        events, ev_ts = _load_events(lo, hi, router=router, min_weight=min_event_weight)

    rows = []
    max_h = max(horizons)
    for sym, df in bars.items():
        close, volume = df['close'], df['volume']
        idx = df.index
        for pos in range(MIN_HISTORY, len(idx) - max_h):
            t = idx[pos]
            if start and t < to_utc_ts(start):
                continue
            if end and t > to_utc_ts(end):
                continue
            pf = _price_features(close, volume, t)
            if pf is None:
                continue
            row = {'symbol': sym, 'date': t, 'close': float(close.iloc[pos])}
            row.update(pf)
            row.update(_macro_features(macro_bars, t) if macro_bars else _zero_macro_features())
            row.update(_calendar_features(t))
            if include_events and events:
                lo_i = bisect.bisect_left(ev_ts, t - timedelta(days=_EVENT_LOOKBACK_DAYS))
                hi_i = bisect.bisect_right(ev_ts, t)
                row.update(_event_features(events[lo_i:hi_i], sym, t))
            else:
                row.update(_zero_event_features())
            row.update(_symbol_onehot(sym))
            for h in horizons:
                fut = float(close.iloc[pos + h])
                ret = fut / row['close'] - 1.0
                row[f'y_ret_{h}'] = ret
                row[f'y_dir_{h}'] = 1 if ret > 0 else 0
            rows.append(row)

    return pd.DataFrame(rows)


def build_feature_matrix(as_of_date=None, symbols=None, include_events=True, router=None,
                         min_event_weight=0.0):
    """Return one feature row per symbol as-of ``as_of_date`` (latest bar <= as_of). No labels."""
    import pandas as pd

    symbols = list(symbols or get_panel_symbols())
    bars = _load_bars(symbols)
    if not bars:
        return pd.DataFrame()

    macro_bars = _load_macro_bars()

    t_cut = to_utc_ts(as_of_date) if as_of_date else None
    events, ev_ts = ([], [])
    if include_events:
        hi = (as_of_date or max(df.index.max() for df in bars.values()).to_pydatetime())
        lo = hi - timedelta(days=_EVENT_LOOKBACK_DAYS + 1)
        events, ev_ts = _load_events(lo, hi, router=router, min_weight=min_event_weight)

    rows = []
    for sym, df in bars.items():
        s = df.loc[:t_cut] if t_cut is not None else df
        if len(s) < MIN_HISTORY:
            continue
        t = s.index[-1]
        pf = _price_features(df['close'], df['volume'], t)
        if pf is None:
            continue
        row = {'symbol': sym, 'date': t, 'close': float(s['close'].iloc[-1])}
        row.update(pf)
        row.update(_macro_features(macro_bars, t) if macro_bars else _zero_macro_features())
        row.update(_calendar_features(t))
        if include_events and events:
            lo_i = bisect.bisect_left(ev_ts, t - timedelta(days=_EVENT_LOOKBACK_DAYS))
            hi_i = bisect.bisect_right(ev_ts, t)
            row.update(_event_features(events[lo_i:hi_i], sym, t))
        else:
            row.update(_zero_event_features())
        row.update(_symbol_onehot(sym))
        rows.append(row)

    return pd.DataFrame(rows)


def feature_columns(df):
    """Feature columns = everything except meta + label columns."""
    return [c for c in df.columns if c not in META_COLS and not c.startswith('y_')]
