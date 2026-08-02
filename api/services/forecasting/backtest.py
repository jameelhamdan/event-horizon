"""Walk-forward backtest for the forecasting layer — the headline evaluation.

Rolling-origin: at each origin t_o, train on rows dated <= t_o (within the train window) and
predict rows dated in (t_o, t_o+step]. Never peeks past the origin. Compares three arms to show
whether the news-event signal actually adds value:

    naive (majority)  →  price-only  →  price + rule-routed events

Reports directional accuracy, macro-F1, ROC-AUC, Brier score and a reliability curve per arm,
per horizon. Writes a JSON report. Self-checks the train/predict split for leakage.

NOTE: each fold's classifier reuses SymbolForecastModel's own hyperparameter tuning (grid x
learning-rate, scored by validation ROC-AUC over an inner chronological split of that fold's
train window — see model.py), but is fit fresh per origin and left uncalibrated; the *served*
model (model.py) is additionally isotonic-calibrated on the full dataset. The reliability curve
here therefore reflects the raw, per-fold-tuned model, not the calibrated served one.
"""

import json
import logging
from datetime import datetime, timedelta, timezone

from django.conf import settings

from . import features as feat
from .routing import get_panel_symbols
from .walkforward import build_origins, iter_folds

logger = logging.getLogger(__name__)


def _metrics(y_true, proba, y_pred):
    import numpy as np
    from sklearn.metrics import accuracy_score, f1_score, roc_auc_score, brier_score_loss

    y_true = np.asarray(y_true)
    proba = np.asarray(proba)
    y_pred = np.asarray(y_pred)
    out = {
        'n': int(len(y_true)),
        'accuracy': round(float(accuracy_score(y_true, y_pred)), 4),
        'f1_macro': round(float(f1_score(y_true, y_pred, average='macro', zero_division=0)), 4),
        'up_rate_true': round(float(y_true.mean()), 4),
    }
    try:
        out['roc_auc'] = round(float(roc_auc_score(y_true, proba)), 4)
    except ValueError:
        out['roc_auc'] = None
    try:
        out['brier'] = round(float(brier_score_loss(y_true, proba)), 4)
    except ValueError:
        out['brier'] = None
    # 10-bin reliability curve
    bins = np.clip((proba * 10).astype(int), 0, 9)
    reliability = []
    for b in range(10):
        mask = bins == b
        if mask.sum():
            reliability.append({
                'bin': b / 10, 'pred_mean': round(float(proba[mask].mean()), 4),
                'emp_freq': round(float(y_true[mask].mean()), 4), 'count': int(mask.sum()),
            })
    out['reliability'] = reliability
    return out


def _row_keys(test):
    """(symbol, date-iso) tuples for ``test``'s rows, in iteration order — lets
    two arms' predictions be joined by row identity instead of trusting that
    two independently-built frames iterate in the same order."""
    return list(zip(test['symbol'].tolist(), test['date'].astype(str).tolist()))


def _run_model_arm(frame, horizon, origins, train_window_days):
    """Train per origin using the *same* tuning logic the served model uses
    (SymbolForecastModel._tune_classifier — grid x learning-rate, scored by
    validation ROC-AUC over a chronological inner split of that fold's train
    window), then refit on the full fold-train data with the winning
    hyperparameters and predict the next step. Returns (y_true, proba, y_pred, keys).

    This used to fit one fixed-hyperparameter LGBMClassifier per fold
    (num_leaves=31, n_estimators=200 always) — a different, untuned model
    from the one actually served, so this backtest's headline numbers never
    reflected the per-symbol tuning work (see capstone/presentation/PRESENTATION.MD §13.5). Reusing
    SymbolForecastModel's own tuning classmethod keeps that one config in
    one place instead of duplicating the grid here.
    """
    from lightgbm import LGBMClassifier

    from .model import LGBM_N_JOBS, SymbolForecastModel

    ycol = f'y_dir_{horizon}'
    cols = feat.feature_columns(frame)
    y_true, proba, y_pred, keys = [], [], [], []

    for t_o, _nxt, train, test in iter_folds(frame, origins, train_window_days):
        if len(train) < 50 or train[ycol].nunique() < 2:
            continue

        X_train = train[cols].astype(float).values
        y_train = train[ycol].astype(int).values

        # Inner chronological split of this fold's train window — same 80/20
        # rule SymbolForecastModel.train() uses — to select hyperparameters
        # without touching the actual test slice.
        n_val = max(10, int(len(train) * 0.2))
        X_tr, X_val = X_train[:-n_val], X_train[-n_val:]
        y_tr, y_val = y_train[:-n_val], y_train[-n_val:]

        if len(y_tr) >= 30 and len(set(y_val.tolist())) >= 2 and len(set(y_tr.tolist())) >= 2:
            try:
                params = SymbolForecastModel._tune_classifier(X_tr, y_tr, X_val, y_val)
            except Exception:  # noqa: BLE001 — fall through to the fixed default below
                params = dict(SymbolForecastModel._DEFAULT_PARAMS)
        else:
            params = dict(SymbolForecastModel._DEFAULT_PARAMS)

        clf = LGBMClassifier(verbose=-1, n_jobs=LGBM_N_JOBS, **params)
        clf.fit(X_train, y_train)
        p = clf.predict_proba(test[cols].astype(float).values)[:, 1]
        proba.extend(p.tolist())
        y_pred.extend((p > 0.5).astype(int).tolist())
        y_true.extend(test[ycol].astype(int).tolist())
        keys.extend(_row_keys(test))

    return y_true, proba, y_pred, keys


def _run_naive_arm(frame, horizon, origins, train_window_days):
    """Majority-class baseline: predict the train window's dominant direction
    (constant proba). Returns (y_true, proba, y_pred, keys)."""
    ycol = f'y_dir_{horizon}'
    y_true, proba, y_pred, keys = [], [], [], []
    for _t_o, _nxt, train, test in iter_folds(frame, origins, train_window_days):
        up_rate = float(train[ycol].mean())
        pred = 1 if up_rate >= 0.5 else 0
        for _ in range(len(test)):
            proba.append(up_rate)
            y_pred.append(pred)
        y_true.extend(test[ycol].astype(int).tolist())
        keys.extend(_row_keys(test))
    return y_true, proba, y_pred, keys


def _paired_bootstrap(y_true_a, proba_a, pred_a, proba_b, pred_b, n_boot=2000, seed=0):
    """Bootstrap significance for arm B vs arm A on the *same* rows (paired by
    row identity — see ``_align_arms``). No scipy in this project, so this is a
    plain numpy resample: per iteration, resample row indices with replacement,
    recompute accuracy for both arms on that resample, and (when both classes
    are present) ROC-AUC too. Returns point estimates, a 95% percentile CI, and
    a two-sided bootstrap p-value for each delta (B - A).
    """
    import numpy as np
    from sklearn.metrics import roc_auc_score

    y = np.asarray(y_true_a)
    pa, pb = np.asarray(proba_a), np.asarray(proba_b)
    ka, kb = np.asarray(pred_a), np.asarray(pred_b)
    n = len(y)

    acc_a = float((ka == y).mean())
    acc_b = float((kb == y).mean())
    try:
        auc_a = float(roc_auc_score(y, pa))
        auc_b = float(roc_auc_score(y, pb))
    except ValueError:
        auc_a = auc_b = None

    rng = np.random.default_rng(seed)
    acc_deltas = np.empty(n_boot)
    auc_deltas = [] if auc_a is not None else None
    for i in range(n_boot):
        idx = rng.integers(0, n, n)
        yb = y[idx]
        acc_deltas[i] = (kb[idx] == yb).mean() - (ka[idx] == yb).mean()
        if auc_deltas is not None and len(np.unique(yb)) == 2:
            try:
                auc_deltas.append(roc_auc_score(yb, pb[idx]) - roc_auc_score(yb, pa[idx]))
            except ValueError:
                pass

    def _summarize(deltas, point):
        if deltas is None or len(deltas) < 100:
            return None
        d = np.asarray(deltas)
        p_value = 2 * min((d <= 0).mean(), (d >= 0).mean())
        return {
            'delta': round(point, 4),
            'ci95': [round(float(np.percentile(d, 2.5)), 4), round(float(np.percentile(d, 97.5)), 4)],
            'p_value': round(float(min(p_value, 1.0)), 4),
        }

    return {
        'n': n,
        'accuracy': _summarize(acc_deltas, acc_b - acc_a),
        'roc_auc': _summarize(auc_deltas, (auc_b - auc_a) if auc_a is not None else None),
    }


def _align_arms(result_a, result_b):
    """Join two (y_true, proba, pred, keys) arm results by row identity, so a
    significance test compares literally the same (symbol, date) predictions
    even if the two frames' internal row order ever diverges. Returns aligned
    (y_true, proba_a, pred_a, proba_b, pred_b) or None if there's no overlap."""
    y_true_a, proba_a, pred_a, keys_a = result_a
    y_true_b, proba_b, pred_b, keys_b = result_b
    idx_b = {k: i for i, k in enumerate(keys_b)}

    y_true, pa, ka, pb, kb = [], [], [], [], []
    for i, k in enumerate(keys_a):
        j = idx_b.get(k)
        if j is None:
            continue
        y_true.append(y_true_a[i])
        pa.append(proba_a[i])
        ka.append(pred_a[i])
        pb.append(proba_b[j])
        kb.append(pred_b[j])

    if len(y_true) < 30:
        return None
    return y_true, pa, ka, pb, kb


def _earliest_price_date(symbols):
    """Earliest daily-bar date across ``symbols`` — the actual floor on how far
    back a backtest can meaningfully reach, regardless of ``years`` requested."""
    from core.models import PriceBar

    row = (
        PriceBar.objects.filter(symbol__in=symbols, interval='1d')
        .order_by('date').values('date').first()
    )
    return row['date'] if row else None


def run_backtest(symbols=None, years=2, step_days=21, train_window_days=None,
                 horizons=None, output_path=None) -> dict:
    """Run the full walk-forward backtest across all arms/horizons; write + return the report."""

    symbols = list(symbols or get_panel_symbols())
    horizons = horizons or settings.FORECAST_HORIZONS_DAYS
    train_window_days = train_window_days or settings.FORECAST_TRAIN_WINDOW_DAYS

    end = datetime.now(timezone.utc)
    start = end - timedelta(days=years * 365)
    # Need history before `start` for features + train window.
    load_start = start - timedelta(days=train_window_days + 60)

    # Requesting more years than the panel actually has price history for would
    # silently produce degenerate/empty early folds (iter_folds just skips them)
    # rather than a clear signal that `years` exceeded what's available — clip
    # `start` to what the data can support instead.
    earliest = _earliest_price_date(symbols)
    if earliest is not None:
        min_start = earliest + timedelta(days=train_window_days + 60)
        if start < min_start:
            logger.warning(
                '[backtest] requested %d years reaches back to %s, but price history for '
                '%s only starts %s — clipping backtest start to %s',
                years, start.date(), symbols, earliest.date(), min_start.date(),
            )
            start = min_start
            load_start = earliest

    logger.info('[backtest] building frames %s … %s', load_start.date(), end.date())
    frame_rules = feat.build_training_frame(symbols, load_start, end, horizons, include_events=True, router='rules')
    frame_price = feat.build_training_frame(symbols, load_start, end, horizons, include_events=False)

    if frame_price.empty:
        return {'error': 'no PriceBar data — run backfill_prices first'}

    origins = build_origins(start, end, step_days)

    report = {
        'generated_at': end.isoformat(),
        'symbols': symbols,
        'horizons': horizons,
        'years': years,
        'start': start.isoformat(),  # actual origin-span start, after any history-availability clipping
        'step_days': step_days,
        'train_window_days': train_window_days,
        'n_origins': len(origins),
        'results': {},
        'caveats': [
            'Reliability curve reflects the raw (uncalibrated) backtest model; served model is calibrated.',
            'Directional prediction of markets is near-random-walk; read accuracy vs the naive baseline.',
        ],
    }

    arms = {
        'naive': ('naive', frame_price),
        'price_only': ('model', frame_price),
        'price_plus_rule_events': ('model', frame_rules),
    }

    for h in horizons:
        report['results'][f'h{h}'] = {}
        arm_results = {}
        for arm, (kind, fr) in arms.items():
            if fr is None or fr.empty:
                report['results'][f'h{h}'][arm] = {'n': 0, 'note': 'no data for this arm'}
                continue
            if kind == 'naive':
                yt, pr, yp, keys = _run_naive_arm(fr, h, origins, train_window_days)
            else:
                yt, pr, yp, keys = _run_model_arm(fr, h, origins, train_window_days)
            report['results'][f'h{h}'][arm] = _metrics(yt, pr, yp) if yt else {'n': 0}
            arm_results[arm] = (yt, pr, yp, keys) if yt else None
            logger.info('[backtest] h%dd %s -> %s', h, arm, report['results'][f'h{h}'][arm].get('accuracy'))

        # Paired bootstrap significance — the comparisons that actually answer
        # "does this arm beat the other one, or is the delta just fold noise":
        # events vs price-only (the thesis question) and price-only vs naive
        # (does the model beat a coin-flip-on-history baseline at all).
        significance = {}
        for label, (name_a, name_b) in (
            ('price_only_vs_naive', ('naive', 'price_only')),
            ('events_vs_price_only', ('price_only', 'price_plus_rule_events')),
        ):
            ra, rb = arm_results.get(name_a), arm_results.get(name_b)
            if ra is None or rb is None:
                continue
            aligned = _align_arms(ra, rb)
            if aligned is None:
                continue
            y_true, pa, ka, pb, kb = aligned
            significance[label] = _paired_bootstrap(y_true, pa, ka, pb, kb)
        report['results'][f'h{h}']['significance'] = significance

    if output_path is None:
        from services.utils import write_report
        output_path = str(write_report('forecast_backtest', f'{end.strftime("%Y%m%dT%H%M%S")}.json', report))
    else:
        with open(output_path, 'w', encoding='utf-8') as fh:
            json.dump(report, fh, indent=2, default=str)
    report['_output_path'] = output_path
    logger.info('[backtest] report written -> %s', output_path)
    return report
