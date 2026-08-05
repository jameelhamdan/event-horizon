---
name: train-forecast-local
description: Train or evaluate the LightGBM forecasting model (services/forecasting/model.py — one SymbolForecastModel per symbol x horizon, each with its own tuned hyperparameters) locally against real production data — for a machine without the shared dev/prod stack running (e.g. testing a feature/routing change before it touches anyone else's environment). Data is pulled via core/management/commands/sync_forecast_data.py, which supports three interchangeable sources — the public API (recommended, no DB exposure), a Mongo URI you already reach securely, or a cached CSV snapshot — into your own local Mongo, after which core/management/commands/train_and_backtest_forecast.py trains every symbol and reports a per-symbol walk-forward accuracy table in one step. Use when asked to train the forecast model on a local machine, test a forecasting change against real data without touching prod, re-run evaluate_forecasting locally, or get per-symbol accuracy numbers.
---

# Train the forecast model locally against real data

The only trained model in this codebase is the LightGBM forecaster
(`services/forecasting/model.py` — classifier + regressor per horizon). It has **no GPU
backend on Apple Silicon** (LightGBM's GPU support is OpenCL/CUDA-only) — training runs
on CPU regardless of machine, and it's cheap enough (seconds to low minutes on this
feature set) that this doesn't matter. The actual point of running it locally is testing
against real data without touching the shared dev/prod box.

**Training and evaluation are read-only against the database.** `train_forecast` writes
only to local disk (`api/forecast_models/*.joblib`); `evaluate_forecasting` writes only a
local JSON report (`results/evaluate_forecasting/`). Confirmed by reading
`services/tasks.py::train_forecast_model_task` and
`services/forecasting/evaluate.py::run_evaluation` — neither calls `.save()`/
`bulk_create()`/`.update()` on anything.

Given that, the approach is: get real `PriceBar` + `Event` data into your **own local**
Mongo (never expose prod's database to make this happen — see the three sources below),
then run the two safe commands against it exactly like production does, unmodified.

## Step 1 — get a local Mongo running

```bash
docker run -d --name eh-mongo-local -p 27017:27017 \
  -e MONGO_INITDB_ROOT_USERNAME=root -e MONGO_INITDB_ROOT_PASSWORD=1234 \
  mongo:8.2
```

(`docker-compose.yml`'s own `mongo` service bind-mounts prod-host-only paths
— don't run that service as-is locally. `api/.env.example`'s default `DATABASE_URL`
already points at `root:1234@localhost:27017`, matching this container.)

## Step 2 — sync real data into it

`manage.py sync_forecast_data` (backed by `services/forecasting/data_sources.py`'s
`ForecastDataSource` adapters + `ForecastDataLoader`) fetches `PriceBar` + `Event` rows
(and the live symbol panel, if available) from one of three sources and loads them into
whatever `DATABASE_URL` you're currently configured for — always your local Mongo, never
the source's own database.

**`--source api` (recommended — no database exposure at all):**
```bash
cd api
python manage.py sync_forecast_data --source api --base-url https://eventhorizonai.dev/api
```
Uses only the same public `/api/events/`, `/api/prices/<symbol>/bars/`, `/api/symbols/`
endpoints the frontend calls — no auth, nothing to open up. `ApiForecastDataSource`
fetches price bars and the ~90 date-windowed event pages concurrently (bounded pool,
`--workers`, default 6), with retry/backoff on transient failures, and adaptively bisects
any date window that looks truncated (hit the API's 500-row-per-request cap) instead of
silently losing events in a dense window.

**`--source mongo` (a Mongo you already reach securely — VPN, a tunnel you control,
a teammate's dev instance):**
```bash
python manage.py sync_forecast_data --source mongo --mongo-uri "mongodb://readonly:***@host:27017/radar-live?authSource=admin"
```
`MongoForecastDataSource` does a raw, read-only `pymongo` read — independent of Django's
own connection, so there's no ambiguity about which database is being read from vs.
written to. **Do not use this to open a production database to the public internet just
for local training** — it's for a connection you already have another secure way to
reach. Read-only credentials strongly preferred.

**`--source csv` (a previously exported snapshot — zero network calls, fully
reproducible):**
```bash
# First, cache a pull (from either source above) to CSV:
python manage.py sync_forecast_data --source api --base-url https://eventhorizonai.dev/api --export-csv ./forecast_snapshot

# Then reuse it as many times as you want, offline:
python manage.py sync_forecast_data --source csv --csv-dir ./forecast_snapshot
```
Useful for sharing a fixed dataset with a teammate, or iterating on a model change
without re-fetching the same window repeatedly.

All three write into the local DB via `ForecastDataLoader.load_into_local_db` — safe to
re-run, but re-running accumulates duplicate rows (training doesn't dedupe by id either
way); start from a clean container (`docker rm -f eh-mongo-local`, repeat Step 1) for an
exact re-sync. `--days` controls the event/price window synced (default 600 —
`FORECAST_TRAIN_WINDOW_DAYS` + buffer).

## Step 3 — train + per-symbol accuracy report, in one command

```bash
python manage.py train_and_backtest_forecast
```

Trains every panel symbol x horizon (`SymbolForecastModel.train()` — tuned per symbol,
see `services/forecasting/model.py`), then runs a 2-year walk-forward backtest per
symbol (`services/forecasting/backtest.py::run_backtest`, whose per-fold classifier
reuses that same tuning logic — see `capstone/presentation/PRESENTATION.MD` §13.5) and
prints a combined accuracy/ROC-AUC/Brier table across all three ablation arms (naive /
price-only / price+events). Both steps are read-only against the database; training
writes only `api/forecast_models/*.joblib`, the backtest writes only
`results/forecast_backtest/*.json`.

Useful flags: `--symbol SPY` (repeatable, scope to one or more symbols), `--horizon 1`
(repeatable, scope to one or more horizons), `--years`/`--step-days` (backtest window
sizing, defaults 2 years / 30-day folds), `--skip-train` (report only, against
already-trained models — e.g. to re-run just the backtest after changing tuning code
without retraining).

For the separate pooled/official evaluation (routing Precision@k + return MAE vs.
zero baseline, `THESIS.md` §12.2's headline numbers):

```bash
python manage.py evaluate_forecasting --days 730
```

## ⚠️ Commands that WRITE — never run these against anything but your own local DB

`route_events`, `backfill_prices`, `fetch_data`, `process_articles`, or anything invoked
via `run_task` (e.g. `run_task run_forecast_task`, `run_task reprocess_corpus_task`) — all
of these write Forecast rows / `Event.affected_indicators` / `PriceBar` rows / Article rows
to whatever `DATABASE_URL` currently points at. Only ever run these against your local Mongo
(e.g. `run_task run_forecast_task` afterward, to see the freshly trained models serving
forecasts locally via `/api/forecasts/latest/`) — never against a `--mongo-uri` value from Step 2.

## Once you have trained models

`manage.py train_and_backtest_forecast`'s printed table is the fast path. For the raw
JSON: each symbol's backtest writes its own timestamped report under
`results/forecast_backtest/`; `evaluate_forecasting` writes one combined report to
`results/evaluate_forecasting/forecasting_report.json` (same shape as `THESIS.md`'s
§12.2). Trained artifacts land at `api/forecast_models/model_{symbol}_h{horizon}.joblib`
(e.g. `model_SPY_h1.joblib`, `model_EURUSD_X_h5.joblib` — one `SymbolForecastModel` per
symbol x horizon, not a shared pooled model), loaded lazily by
`services/forecasting/model.py`, so a local `python manage.py run_task run_forecast_task`
afterward will use them immediately.
