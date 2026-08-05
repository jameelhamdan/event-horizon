"""LightGBM forecasting models: one ``SymbolForecastModel`` per (symbol, horizon)
— not pooled across the panel, and not sharing hyperparameters either.

A walk-forward backtest scoped per symbol showed why the model should be
per-symbol at all: at the 5-day horizon SPY and EUR/USD get a real
accuracy/ROC-AUC lift from the routed-event signal, while Crude Oil is
actively hurt by it — a single pooled model forces all of that through one
tree ensemble, so oil's noise degrades the symbols where the signal is real.
A feature-importance check on that old pooled model also showed event/news
features carrying real split-importance (34-40%) without generalizing (worse
Brier than naive) — a sign the shared, fixed hyperparameters (particularly
``num_leaves``/``n_estimators``, which set model capacity) were letting it
overfit. So each symbol now also gets its own tuned hyperparameters, selected
against its own chronological holdout via a small grid + LightGBM's built-in
early stopping — not a single fixed config applied everywhere. See
capstone/presentation/PRESENTATION.MD §13.5 for the measured numbers behind both
decisions.

  * classifier  → calibrated P(up)        → ``direction``
  * regressor   → predicted return (%)    → ``predicted_price`` + confidence band

Artifacts persist to ``settings.FORECAST_MODEL_DIR`` as
``model_{symbol}_h{horizon}.joblib`` — the whole ``SymbolForecastModel``
instance, not a separate dict, so there's nothing to keep in sync between the
object and what's on disk. Loads lazily (cached per (symbol, horizon)).
LightGBM/sklearn/joblib are optional at import time: if missing, training
raises a clear error and prediction returns an empty list.
"""

import logging
import os
import re
from datetime import datetime, timezone

from django.conf import settings

from .features import feature_columns

# LightGBM defaults n_jobs to every visible CPU. This task runs on the `bulk`
# queue (services/task_registry.py), whose container has no OMP_NUM_THREADS/
# MKL_NUM_THREADS cap (docker-compose.yml worker-bulk) — left uncapped,
# training would compete for the same 12 logical threads the heavy-* queues'
# processes already fully claim between them (docker-compose.yml), the same
# oversubscription pathology commit 1d2df6e fixed for the old single heavy queue.
# 4 matches worker-bulk's OMP_NUM_THREADS/MKL_NUM_THREADS env caps.
LGBM_N_JOBS = 4

logger = logging.getLogger(__name__)


def _require_libs():
    try:
        import joblib  # noqa: F401
        import lightgbm  # noqa: F401
        import numpy  # noqa: F401
        import sklearn  # noqa: F401
    except ImportError as exc:
        raise RuntimeError(
            'Forecasting requires lightgbm, scikit-learn, joblib, numpy — '
            f'install them (pip install -r requirements.txt). Missing: {exc.name}'
        ) from exc


class SymbolForecastModel:
    """Classifier + regressor for exactly one (symbol, horizon) pair. Owns its
    own fitted models, its own tuned hyperparameters, and its own persistence
    — every symbol is trained, tuned, and served independently of every other
    symbol.
    """

    # Small, fixed hyperparameter grid — spans today's original config down to
    # more regularized. Kept short deliberately: 5 candidates x 2 models
    # (classifier + regressor) x panel size x horizons is already dozens of
    # small LightGBM fits per full training run.
    _PARAM_GRID = [
        # High-capacity tier — headroom above the previous num_leaves=31 top, so
        # the grid can actually reach a more expressive fit on the symbols/arms
        # where the validation split rewards it, instead of capping there.
        {'num_leaves': 63, 'min_child_samples': 20, 'reg_alpha': 0.0, 'reg_lambda': 0.0},
        {'num_leaves': 63, 'min_child_samples': 40, 'reg_alpha': 0.1, 'reg_lambda': 0.1},
        {'num_leaves': 31, 'min_child_samples': 20, 'reg_alpha': 0.0, 'reg_lambda': 0.0},
        {'num_leaves': 31, 'min_child_samples': 40, 'reg_alpha': 0.1, 'reg_lambda': 0.1},
        {'num_leaves': 15, 'min_child_samples': 20, 'reg_alpha': 0.0, 'reg_lambda': 0.0},
        {'num_leaves': 15, 'min_child_samples': 40, 'reg_alpha': 0.1, 'reg_lambda': 0.1},
        {'num_leaves': 15, 'min_child_samples': 60, 'reg_alpha': 0.3, 'reg_lambda': 0.3},
        {'num_leaves': 7, 'min_child_samples': 20, 'reg_alpha': 0.1, 'reg_lambda': 0.1},
        {'num_leaves': 7, 'min_child_samples': 40, 'reg_alpha': 0.3, 'reg_lambda': 0.3},
        {'num_leaves': 7, 'min_child_samples': 60, 'reg_alpha': 0.5, 'reg_lambda': 0.5},
        {'num_leaves': 5, 'min_child_samples': 60, 'reg_alpha': 0.5, 'reg_lambda': 0.5},
        # Extra low-capacity tier: with ~20 features over ~400 rows/symbol, the
        # panel's noisiest arm (price+events, see model.train()'s docstring)
        # needs headroom past num_leaves=7 to actually get picked when it's
        # what the validation split rewards, not just a floor the grid implies
        # but never reaches.
        {'num_leaves': 3, 'min_child_samples': 80, 'reg_alpha': 1.0, 'reg_lambda': 1.0},
    ]
    # Tuned as an outer dimension alongside _PARAM_GRID (capacity/regularization)
    # rather than folded into it — every candidate below is tried at every
    # learning rate, so early stopping picks n_estimators for that combination
    # specifically instead of assuming one fixed step size fits every symbol.
    _LEARNING_RATES = [0.02, 0.03, 0.05, 0.08, 0.10]
    _TUNE_N_ESTIMATORS_CEILING = 500
    _TUNE_EARLY_STOPPING_ROUNDS = 30
    _SUBSAMPLE = 0.8
    _COLSAMPLE = 0.8
    # Fallback if tuning itself fails (e.g. a validation slice too small/uniform
    # to score) — matches the single config every symbol used before this class
    # existed, so a tuning failure degrades to the old, known-safe behavior.
    _DEFAULT_PARAMS = {
        'num_leaves': 31, 'min_child_samples': 20, 'reg_alpha': 0.0, 'reg_lambda': 0.0,
        'n_estimators': 300, 'learning_rate': 0.05, 'subsample': 0.8, 'colsample_bytree': 0.8,
    }

    _cache: dict[tuple[str, int], 'SymbolForecastModel'] = {}

    def __init__(self, symbol: str, horizon: int):
        self.symbol = symbol
        self.horizon = horizon
        self.clf = None
        self.reg = None
        self.vol_reg = None
        self.columns: list[str] | None = None
        self.resid_std: float | None = None
        self.n_samples: int | None = None
        self.clf_params: dict | None = None
        self.reg_params: dict | None = None
        self.vol_reg_params: dict | None = None
        self.model_version: str | None = None
        self.trained_at: str | None = None
        self.n_val: int | None = None
        self.benchmarks: dict | None = None

    # ── persistence ──────────────────────────────────────────────────────

    @staticmethod
    def _safe_symbol(symbol: str) -> str:
        """Filesystem-safe encoding of a symbol like 'EURUSD=X' or '^VIX'."""
        return re.sub(r'[^A-Za-z0-9]+', '_', symbol).strip('_')

    @classmethod
    def _path(cls, symbol: str, horizon: int) -> str:
        return os.path.join(settings.FORECAST_MODEL_DIR, f'model_{cls._safe_symbol(symbol)}_h{horizon}.joblib')

    @classmethod
    def _metadata_path(cls, symbol: str, horizon: int) -> str:
        return os.path.join(settings.FORECAST_MODEL_DIR, f'model_{cls._safe_symbol(symbol)}_h{horizon}.meta.json')

    def _write_metadata(self) -> None:
        """Sidecar JSON next to the .joblib artifact — trained_at/model_version,
        held-out benchmarks (val_accuracy/val_roc_auc/val_regressor_mae, computed
        in train() on the same chronological holdout used for hyperparameter
        tuning), hyperparameters, and library versions. Human-readable without
        unpickling the model, and the thing to check "when was this last trained
        and how good was it" without re-running a backtest."""
        import json

        import lightgbm
        import sklearn

        metadata = {
            'symbol': self.symbol,
            'horizon_days': self.horizon,
            'trained_at': self.trained_at,
            'model_version': self.model_version,
            'n_samples': self.n_samples,
            'n_val': self.n_val,
            'columns': self.columns,
            'clf_params': self.clf_params,
            'reg_params': self.reg_params,
            'vol_reg_params': self.vol_reg_params,
            'resid_std': self.resid_std,
            'benchmarks': self.benchmarks,
            'library_versions': {
                'lightgbm': lightgbm.__version__,
                'scikit-learn': sklearn.__version__,
            },
        }
        with open(self._metadata_path(self.symbol, self.horizon), 'w', encoding='utf-8') as fh:
            json.dump(metadata, fh, indent=2, default=str)

    def save(self) -> None:
        import joblib
        os.makedirs(settings.FORECAST_MODEL_DIR, exist_ok=True)
        joblib.dump(self, self._path(self.symbol, self.horizon))
        self._write_metadata()
        type(self)._cache[(self.symbol, self.horizon)] = self

    @classmethod
    def load(cls, symbol: str, horizon: int) -> 'SymbolForecastModel | None':
        """Load (and cache) the model for (``symbol``, ``horizon``), or None if not trained."""
        key = (symbol, horizon)
        if key in cls._cache:
            return cls._cache[key]
        path = cls._path(symbol, horizon)
        if not os.path.exists(path):
            return None
        try:
            import joblib
            instance = joblib.load(path)
            cls._cache[key] = instance
            return instance
        except Exception as exc:  # noqa: BLE001
            logger.warning('[model] failed to load %s h%d artifact: %s', symbol, horizon, exc)
            return None

    @classmethod
    def clear_cache(cls) -> None:
        cls._cache.clear()

    # ── hyperparameter selection ────────────────────────────────────────

    @classmethod
    def _tune_classifier(cls, X_tr, y_tr, X_val, y_val) -> dict:
        """Grid-search + early-stopping over ``_PARAM_GRID`` x ``_LEARNING_RATES``
        against a chronological holdout; scores by validation ROC-AUC — the same
        metric the walk-forward backtest reports, so tuning optimizes what we
        actually measure rather than a proxy (log-loss rewards well-calibrated
        probabilities, not correct ranking, and the two diverge on the small,
        noisy validation slices a single symbol produces)."""
        from lightgbm import LGBMClassifier, early_stopping, log_evaluation
        from sklearn.metrics import roc_auc_score

        # AUC is undefined for a single-class holdout — fall back to the first
        # candidate's fit rather than erroring the whole tuning pass.
        if len(set(y_val.tolist())) < 2:
            params = {**cls._PARAM_GRID[0], 'learning_rate': cls._LEARNING_RATES[1]}
            m = LGBMClassifier(
                n_estimators=cls._TUNE_N_ESTIMATORS_CEILING, subsample=cls._SUBSAMPLE,
                colsample_bytree=cls._COLSAMPLE, verbose=-1, n_jobs=LGBM_N_JOBS, **params,
            )
            m.fit(X_tr, y_tr)
            return {**params, 'n_estimators': cls._TUNE_N_ESTIMATORS_CEILING, 'subsample': cls._SUBSAMPLE, 'colsample_bytree': cls._COLSAMPLE}

        best_params, best_score, best_n = None, -float('inf'), cls._TUNE_N_ESTIMATORS_CEILING
        for params in cls._PARAM_GRID:
            for lr in cls._LEARNING_RATES:
                m = LGBMClassifier(
                    n_estimators=cls._TUNE_N_ESTIMATORS_CEILING, learning_rate=lr,
                    subsample=cls._SUBSAMPLE, colsample_bytree=cls._COLSAMPLE, verbose=-1,
                    n_jobs=LGBM_N_JOBS, **params,
                )
                m.fit(
                    X_tr, y_tr, eval_set=[(X_val, y_val)], eval_metric='binary_logloss',
                    callbacks=[early_stopping(cls._TUNE_EARLY_STOPPING_ROUNDS, verbose=False), log_evaluation(0)],
                )
                score = roc_auc_score(y_val, m.predict_proba(X_val)[:, 1])
                if score > best_score:
                    best_score = score
                    best_params = {**params, 'learning_rate': lr}
                    best_n = m.best_iteration_ or cls._TUNE_N_ESTIMATORS_CEILING
        return {
            **best_params, 'n_estimators': best_n,
            'subsample': cls._SUBSAMPLE, 'colsample_bytree': cls._COLSAMPLE,
        }

    @classmethod
    def _tune_regressor(cls, X_tr, y_tr, X_val, y_val) -> dict:
        """Same idea as ``_tune_classifier`` (grid x learning rate), scored by
        validation MAE — the metric the regressor is actually judged on."""
        from lightgbm import LGBMRegressor, early_stopping, log_evaluation
        from sklearn.metrics import mean_absolute_error

        best_params, best_score, best_n = None, float('inf'), cls._TUNE_N_ESTIMATORS_CEILING
        for params in cls._PARAM_GRID:
            for lr in cls._LEARNING_RATES:
                m = LGBMRegressor(
                    n_estimators=cls._TUNE_N_ESTIMATORS_CEILING, learning_rate=lr,
                    subsample=cls._SUBSAMPLE, colsample_bytree=cls._COLSAMPLE, verbose=-1,
                    n_jobs=LGBM_N_JOBS, **params,
                )
                m.fit(
                    X_tr, y_tr, eval_set=[(X_val, y_val)], eval_metric='l1',
                    callbacks=[early_stopping(cls._TUNE_EARLY_STOPPING_ROUNDS, verbose=False), log_evaluation(0)],
                )
                score = mean_absolute_error(y_val, m.predict(X_val))
                if score < best_score:
                    best_score = score
                    best_params = {**params, 'learning_rate': lr}
                    best_n = m.best_iteration_ or cls._TUNE_N_ESTIMATORS_CEILING
        return {
            **best_params, 'n_estimators': best_n,
            'subsample': cls._SUBSAMPLE, 'colsample_bytree': cls._COLSAMPLE,
        }

    # ── training ─────────────────────────────────────────────────────────

    def train(self, frame) -> 'SymbolForecastModel':
        """Fit this symbol's classifier + regressor on ``frame`` (may contain
        other symbols too — filtered to ``self.symbol`` here) with
        per-symbol-tuned hyperparameters; persist + return self."""
        _require_libs()
        import numpy as np
        from lightgbm import LGBMClassifier, LGBMRegressor
        from sklearn.calibration import CalibratedClassifierCV

        horizon = self.horizon
        ycol_dir, ycol_ret = f'y_dir_{horizon}', f'y_ret_{horizon}'
        df = frame[frame['symbol'] == self.symbol].dropna(subset=[ycol_dir, ycol_ret])
        # sym_* one-hot columns are constant (always 1 for self, 0 for every
        # other symbol) once filtered to a single symbol here — zero signal,
        # but still eat into colsample_bytree's per-split sampling budget.
        cols = [c for c in feature_columns(df) if not c.startswith('sym_')]
        X = df[cols].astype(float).values
        y_dir = df[ycol_dir].astype(int).values
        y_ret = df[ycol_ret].astype(float).values

        n = len(df)
        if n < 50 or len(np.unique(y_dir)) < 2:
            raise RuntimeError(f'{self.symbol} h{horizon}: not enough/balanced data to train (n={n})')

        # Chronological holdout (last 20%) — used both to select hyperparameters
        # below and to estimate resid_std out-of-sample. One split, one
        # definition of "held out", reused for both purposes.
        n_val = max(10, int(n * 0.2))
        X_tr, X_val = X[:-n_val], X[-n_val:]
        y_dir_tr, y_dir_val = y_dir[:-n_val], y_dir[-n_val:]
        y_ret_tr, y_ret_val = y_ret[:-n_val], y_ret[-n_val:]

        try:
            clf_params = self._tune_classifier(X_tr, y_dir_tr, X_val, y_dir_val)
        except Exception as exc:  # noqa: BLE001
            logger.warning('%s h%d: classifier tuning failed (%s) — using default params', self.symbol, horizon, exc)
            clf_params = dict(self._DEFAULT_PARAMS)
        try:
            reg_params = self._tune_regressor(X_tr, y_ret_tr, X_val, y_ret_val)
        except Exception as exc:  # noqa: BLE001
            logger.warning('%s h%d: regressor tuning failed (%s) — using default params', self.symbol, horizon, exc)
            reg_params = dict(self._DEFAULT_PARAMS)

        # Magnitude/volatility head — predicts |return|, not signed return. Separate
        # from `reg` above (which predicts signed % change): a 2026-08-01 walk-forward
        # check found this target has a real, Bonferroni-surviving edge (p=0.001 at the
        # 5-day horizon) that the signed-direction/return targets never showed — see
        # THESIS.md §12.3. Tuned identically to `reg` (same _tune_regressor, scored by
        # validation MAE) but against |y_ret| instead of y_ret.
        y_vol_tr, y_vol_val = np.abs(y_ret_tr), np.abs(y_ret_val)
        try:
            vol_reg_params = self._tune_regressor(X_tr, y_vol_tr, X_val, y_vol_val)
        except Exception as exc:  # noqa: BLE001
            logger.warning('%s h%d: volatility-regressor tuning failed (%s) — using default params', self.symbol, horizon, exc)
            vol_reg_params = dict(self._DEFAULT_PARAMS)

        base_clf = LGBMClassifier(verbose=-1, n_jobs=LGBM_N_JOBS, **clf_params)
        clf = base_clf
        try:
            method = 'isotonic' if n >= 500 else 'sigmoid'
            clf = CalibratedClassifierCV(base_clf, method=method, cv=3)
            clf.fit(X, y_dir)
        except Exception as exc:  # noqa: BLE001
            logger.warning('%s h%d: calibration failed (%s) — using raw classifier', self.symbol, horizon, exc)
            clf = base_clf
            clf.fit(X, y_dir)

        reg = LGBMRegressor(verbose=-1, n_jobs=LGBM_N_JOBS, **reg_params)
        reg.fit(X, y_ret)

        y_vol = np.abs(y_ret)
        vol_reg = LGBMRegressor(verbose=-1, n_jobs=LGBM_N_JOBS, **vol_reg_params)
        vol_reg.fit(X, y_vol)

        # resid_std on the same held-out slice, using the tuned reg params, so
        # the confidence band reflects out-of-sample error under this symbol's
        # actual model, not a generic one.
        val_reg = LGBMRegressor(verbose=-1, n_jobs=LGBM_N_JOBS, **reg_params)
        val_reg.fit(X_tr, y_ret_tr)
        val_reg_pred = val_reg.predict(X_val)
        resid_std = float(np.std(y_ret_val - val_reg_pred))

        # Held-out benchmarks for the metadata sidecar (see save()) — a classifier
        # fit on X_tr only (not the calibrated, full-data `clf` above) scored
        # against the same holdout tuning already used, so this reflects genuine
        # out-of-sample performance rather than a train-set score.
        from sklearn.metrics import accuracy_score, mean_absolute_error, roc_auc_score
        val_clf = LGBMClassifier(verbose=-1, n_jobs=LGBM_N_JOBS, **clf_params)
        val_clf.fit(X_tr, y_dir_tr)
        val_proba = val_clf.predict_proba(X_val)[:, 1]

        # Held-out volatility-head benchmark, same pattern as val_reg above: fit fresh
        # on X_tr only, score against y_vol_val, and compare to the naive baseline of
        # "predict the training window's mean |return|" — the equivalent of this
        # project's naive/persistence arm, but for magnitude instead of direction.
        val_vol_reg = LGBMRegressor(verbose=-1, n_jobs=LGBM_N_JOBS, **vol_reg_params)
        val_vol_reg.fit(X_tr, y_vol_tr)
        val_vol_pred = val_vol_reg.predict(X_val)
        naive_vol_pred = np.full_like(y_vol_val, float(np.mean(y_vol_tr)))

        benchmarks = {
            'val_accuracy': float(accuracy_score(y_dir_val, (val_proba > 0.5).astype(int))),
            'val_roc_auc': float(roc_auc_score(y_dir_val, val_proba)) if len(np.unique(y_dir_val)) > 1 else None,
            'val_regressor_mae': float(mean_absolute_error(y_ret_val, val_reg_pred)),
            'val_volatility_mae': float(mean_absolute_error(y_vol_val, val_vol_pred)),
            'val_volatility_naive_mae': float(mean_absolute_error(y_vol_val, naive_vol_pred)),
        }

        self.clf = clf
        self.reg = reg
        self.vol_reg = vol_reg
        self.columns = cols
        self.resid_std = resid_std
        self.n_samples = n
        self.n_val = n_val
        self.clf_params = clf_params
        self.reg_params = reg_params
        self.vol_reg_params = vol_reg_params
        self.benchmarks = benchmarks
        self.model_version = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
        self.trained_at = datetime.now(timezone.utc).isoformat()
        self.save()
        logger.info(
            '[model] trained %s h%dd on %d samples (clf=%s, reg=%s) -> %s',
            self.symbol, horizon, n, clf_params, reg_params, self._path(self.symbol, horizon),
        )
        return self

    # ── inference ────────────────────────────────────────────────────────

    def predict_rows(self, group_df) -> list[dict]:
        """Predict for rows already known to belong to this symbol."""
        if self.clf is None or self.reg is None or group_df.empty:
            return []

        from .confidence import get_confidence_gate, volatility_signal_validated

        X = group_df.reindex(columns=self.columns, fill_value=0.0).astype(float).values
        proba_up = self.clf.predict_proba(X)[:, 1]
        ret = self.reg.predict(X)
        # getattr, not self.vol_reg: artifacts trained before this attribute existed
        # were unpickled without it (joblib restores __dict__ directly, doesn't
        # re-run __init__) — fall back to None instead of an AttributeError.
        vol_reg = getattr(self, 'vol_reg', None)
        vol_pred = vol_reg.predict(X) if vol_reg is not None else None
        resid = self.resid_std
        gate = get_confidence_gate(self.symbol, self.horizon)

        out = []
        for i, row in enumerate(group_df[['symbol', 'close', 'date']].itertuples(index=False)):
            p = float(proba_up[i])
            r = float(ret[i])
            close = float(row.close)
            direction = 'up' if p > 0.55 else 'down' if p < 0.45 else 'neutral'
            predicted_price = close * (1 + r)
            # validated_signal: True only for a (symbol, horizon) with an out-of-sample-
            # validated confidence gate (services/forecasting/confidence.py) AND a
            # prediction that actually clears its threshold — never True from the
            # default 0.55/0.45 'direction' split alone, which has no such validation.
            validated_signal = bool(
                gate and gate['direction'] == 'up' and p >= gate['threshold']
            )
            out.append({
                'symbol': row.symbol,
                'horizon_days': self.horizon,
                'proba_up': round(p, 4),
                'direction': direction,
                'predicted_change_pct': round(r * 100, 4),
                'predicted_price': round(predicted_price, 4),
                'band_low': round(close * (1 + r - resid), 4),
                'band_high': round(close * (1 + r + resid), 4),
                'confidence': round(abs(p - 0.5) * 2, 4),
                'validated_signal': validated_signal,
                'predicted_volatility_pct': round(float(vol_pred[i]) * 100, 4) if vol_pred is not None else None,
                # True only for symbols where the volatility head has actually beaten
                # a naive baseline in a real walk-forward, paired-bootstrap test
                # (CL=F, SPY as of 2026-08-01) — see confidence.py's provenance note.
                'volatility_signal_validated': volatility_signal_validated(row.symbol),
                'current_value': round(close, 4),
                'model_version': self.model_version,
                'as_of_date': row.date.to_pydatetime(),
            })
        return out

    @classmethod
    def predict_batch(cls, features_df, horizon: int) -> list[dict]:
        """Predict for every row in ``features_df`` (from build_feature_matrix),
        using each row's own symbol's model. Rows whose symbol has no trained
        model yet are skipped, not a batch-wide failure."""
        if features_df.empty:
            return []
        out = []
        for symbol, group in features_df.groupby('symbol'):
            model = cls.load(symbol, horizon)
            if model is None:
                continue
            out.extend(model.predict_rows(group))
        return out
