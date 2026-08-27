# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this project is

**Event Horizon** (`eventhorizonai.dev`) — a live global-event map that ingests news from RSS sources, runs NLP and LLM analysis on each article, clusters articles into geographic events, streams real-time market/earthquake data, and serves it all via a DRF API to a React + Leaflet SPA.

## Git conventions

Never add a `Co-Authored-By: Claude ...` (or any Claude-model) trailer to commit messages in this repo — enforced by a `commit-msg` hook at `.githooks/commit-msg` (activate locally with `git config core.hooksPath .githooks`), but don't rely on the hook alone: never write the trailer in the first place.

### Versioning

Two version numbers, bumped together in the commit that ships a change, and both named in the commit subject — `<summary> (vX.Y.Z FE / A.B.C BE)`:

- **Backend** — `api/version.txt` is the single source of truth. It is the only one read at runtime (`api/app/__init__.py` loads it into `app.__version__`, which `settings/base.py` turns into `VERSION`/`ANNOTATOR_VERSION` and the `X-App-Version` response header (`app/middleware.py`)). `api/pyproject.toml`'s `version` is a **mirror** with no runtime effect (`[tool.uv] package = false`, so nothing builds a dist from it) — keep it equal to `version.txt` anyway, since a stale value there is a trap for anyone reading the manifest first. The two had drifted to 2.35.0 vs 2.49.3 before being reconciled at 2.50.0.
- **Frontend** — `ui/package.json`'s `version`. Update `ui/package-lock.json`'s two `version` fields to match (root and `packages.""`); `npm ci` tolerates the mismatch, but leaving it drifting defeats the point of naming the version in the commit.

`ANNOTATOR_VERSION` is derived from the backend version, and `annotate_deferred_batch_task`'s self-healing skip compares against it — so a backend bump is what makes a deploy re-annotate rows classified under an older commit. Don't bump it to "tidy up" without intending that.

## Commands

### Backend (Django — run from `api/`)

```bash
# Run the dev server (requires Mongo + Redis or TASK_QUEUE_ENABLED=false)
python manage.py runserver

# Run all migrations
python manage.py migrate

# Trigger a pipeline task manually (--sync runs in-process, no worker needed)
python manage.py run_task pipeline_tick_task --sync
python manage.py run_task dispatch_stage_task stage_name=annotate --sync

# Smoke-test LLM routing for a given role
python manage.py test_llm --role analyzer_lite --prompt "your prompt"

# Capstone evaluation (needs Mongo with real data; writes JSON reports to results/<command>/)
python manage.py evaluate_forecasting   # routing Precision@k + walk-forward 24h return MAE
python manage.py evaluate_freshness     # fetch→map latency P50/P95/P99

# Live LLM-provider connectivity test (reads .env.app, makes real calls)
python api/tests/tests_llm_providers.py
python api/tests/tests_llm_providers.py --provider groq

# Unit tests — dependency-light, no Mongo/network needed (plain assert functions,
# not unittest.TestCase, so `manage.py test` won't discover them). Run the whole
# suite (~100s, this is what CI runs); tests/__main__.py auto-discovers every
# tests/tests_*.py, so there is no list here to keep in sync:
python -m tests

python -m tests --list                    # show what would run
python -m tests tests_scoring tests_email # specific modules
python -m tests --timeout 60              # per-module timeout (default 900s)
python -m tests --network                 # also run tests_llm_providers (real API calls)

# Each module is still standalone-runnable, which is the fastest way to iterate:
DJANGO_SETTINGS_MODULE=settings.base python -m tests.tests_forecast   # slower (LightGBM roundtrip)

# Anything reached from a test must be DB-free: get_panel_symbols() and friends
# swallow connection errors, but pymongo blocks for serverSelectionTimeoutMS
# before raising, so an unmocked call hangs rather than failing. Patch the loader
# (see tests_forecast.py::_patch_loaders) rather than relying on the fallback.

# Known coverage gaps (dependency-heavy or need real mocking — not yet covered):
# services/tasks.py, services/newsletter/, services/llm/discovery.py,
# services/processing/clustering.py (needs a real sentence-transformer download)

# Lint (dev-only tooling, not in the Docker image — uv pip install -e '.[dev]' or pip install -e '.[dev]')
ruff check .
ruff check --fix .   # quote style (Q) is auto-fixable — the codebase is single-quoted
```

### Frontend (from `ui/`)

```bash
npm run dev          # Vite dev server
npm run build        # tsc + Vite production build
npm run typecheck    # tsc --noEmit
npm run lint         # ESLint
npm run format       # Prettier
```

### Docker (full stack)

```bash
docker compose up -d                              # start everything
docker compose up -d api worker-heavy-live         # restart specific services
```

## Environment

Copy `api/.env.example` to `api/.env` (or `.env.app` at the project root). Key settings:

- `TASK_QUEUE_ENABLED=false` — tasks run synchronously; no Redis/worker required locally.
- `DATABASE_URL` — MongoDB connection string (default `mongodb://root:1234@localhost:27017/radar-live?authSource=admin`).
- LLM credentials go in env (`GROQ_API_KEYS`, `CEREBRAS_API_KEYS`, `MISTRAL_API_KEYS`, `OPENROUTER_API_KEYS`, `OLLAMA_BASE_URL`); routing logic is in `settings/base.py` `LLM_ROUTES`. The LLM only handles category/sub-category/geo/intensity classification and newsletter/topic-enrichment prose — sentiment, translation, topic tagging, and event routing all run on local models (see LLM routing below).

## Architecture

### Backend layout

```
api/                       PYTHONPATH root inside Docker (/app)
  app/                     WSGI/ASGI entry, root URLconf, middleware
  core/                    Django app — Source, Article, Event, Topic, PriceTick,
                           EarthquakeRecord, StaticPoint, MarketSymbol
  accounts/                Custom User model (AUTH_USER_MODEL = 'accounts.User')
  api/                     DRF views + serializers — all public endpoints live here
  newsletter/              DailyNewsletter + Subscriber models, newsletter tasks
                           (single opt-in — SubscribeView activates immediately;
                           generate 06:00 + send 06:30 daily, see api/crontab)
  alerts/                  AlertSubscription — per-symbol "email me when this
                           moves" (confirm-gated), check_move_alerts_task every
                           30m, gated by ALERTS_ENABLED
  misc/                    EmailLog model
  services/                Stateless Python services (no models)
    tasks.py               All task functions — plain Python, no decorator
    queue.py               enqueue() helper — sync fallback when TASK_QUEUE_ENABLED=False
    llm/                   LLM client package. Public surface is __init__ (get_llm_service,
                           get_provider, strip_code_fences, LLMError, resolved_provider_names);
                           internals split by concern — providers.py (OpenAI-compat + Ollama
                           adapters), fallback.py (strict-priority + balanced groups),
                           registry.py (specs/factories), rotation.py (API-key round-robin),
                           throttle.py (Ollama concurrency cap), telemetry.py (call stats),
                           text.py (response/config parsing), discovery.py (OpenRouter models)
    processing/            annotator.py (annotate stage: LLM-free NLP — zero-shot
                           NLI category (primary) + prototype-cosine sub-category
                           + NER + rules + VADER/FinBERT/translation),
                           refiner.py (refine stage: zeroshot/ollama/cloud judge over
                           historical/backfill low-confidence output, REFINE_PROVIDER),
                           analyzer.py (cloud LLM prompt client — primary analyzer
                           for the 'analyze' stage's live traffic, and refiner's
                           'cloud' provider for historical),
                           taxonomy.py (category tree + prototypes + intensity priors),
                           geocode.py (gazetteer + aliases),
                           vader.py (local, sentiment), finbert.py (local, financial
                           sentiment), clustering.py
    translation/           Local EN→AR translation (MarianMT) — replaces LLM-generated translations
    topics/                matcher.py (EmbeddingTopicMatcher — local, default, semantic;
                           TopicMatcher — keyword fallback, used when the embedding model
                           can't load and for retroactive tagging), scraper.py, dedup.py,
                           sources/ (WikipediaCurrentEventsAdapter)
    streams/               prices.py, earthquakes.py, forex.py — BaseStream.run()
                           re-raises fetch/save failures so a broken stream surfaces as a
                           FAILED TaskRun instead of a silent success-with-0
    data/                  DataService, rss.py (feedparser),
                           historical.py + wikipedia.py + wayback.py (historical backfill
                           discovery: Wikipedia Current Events monthly pages are the primary
                           path — curated per-day events with citations; per-publisher
                           supplements are Wayback front-page mining for recency-only-sitemap
                           publishers (wayback.py FRONTPAGES registry; paced client, optional
                           WAYBACK_PROXY_URL) and sitemap discovery for deep-archive ones;
                           bodies fetched live with Wayback capture fallback)
    scoring/               ImportanceScorer — source-weight/corroboration/floor
                           post-processing over the annotate stage's rules base (no LLM)
    workflow/              articles.py, events.py, topics.py — per-stage orchestration glue
                           (fetch/annotate/refine article flow, event aggregation, topic discover/
                           refresh/enrich) that doesn't belong in a single stateless module
    newsletter/            generator.py (LLM), sender.py (Markdown→HTML→SES)
    email/                 mailer.py, providers.py — SES wrapper used by newsletter + accounts
    forecasting/           routing.py (deterministic rules-based event→symbol routing),
                           features.py/model.py (as-of feature frame + LightGBM clf+reg),
                           training.py (train a full symbol x horizon panel — shared by the
                           daily cron task and manage.py train_and_backtest_forecast; the
                           daily cron task trains via use_gate=True, router='rules' — see
                           gating.py below, so events features are only applied where
                           evidence-validated, not uniformly across the panel),
                           gating.py (per-(symbol, horizon) evidence gate — events_enabled()
                           decides whether a pair trains on event features at all;
                           get_min_event_weight() supplies a per-pair routing-confidence
                           floor override on top of the global default, currently just
                           GC=F 1d; both persisted as JSON artifacts next to the .joblib
                           models), confidence.py (serve-time confidence gate — separate
                           from gating.py: decides whether a *given prediction's*
                           probability is validated-confident enough to flag
                           validated_signal=True; currently only GC=F 1d is live, see
                           THESIS.md §12.3 for why GC=F 5d/SPY 5d were retracted),
                           walkforward.py (shared rolling-origin fold splitting used by both
                           backtest.py and evaluate.py), backtest.py (walk-forward, 3 ablation
                           arms), history.py (PriceBar OHLC backfill), evaluate.py (capstone
                           eval: routing Precision@k + return MAE vs zero baseline)
    routing/               __init__.py — thin wrapper around forecasting/routing.py that
                           persists Event.affected_indicators (route_events()); no LLM path
    eval/                  pipeline_live.py — sample/hydrate/classify/refine pipeline backing
                           manage.py eval_pipeline_live; the command itself is just argument
                           parsing + wiring over this
  migrations/              Centralized — all apps map here via MIGRATION_MODULES
  tests/                   Management-command e2e tests + offline unit tests
  pyproject.toml           Runtime deps ([project.dependencies]), dev extra ([project.optional-dependencies].dev — currently just ruff, not installed in Docker), torch CPU index (tool.uv.sources), and ruff lint config (tool.ruff — F + E9/W6/E502 rules only, no style rules)
```

### Task execution model

Tasks are Celery tasks (`@shared_task`) in `services/tasks.py` and `newsletter/tasks.py` — calling one directly as a plain function still runs it synchronously. The `enqueue()` helper in `services/queue.py` wraps Celery (Redis broker); when `TASK_QUEUE_ENABLED=False` it calls the function directly instead of `apply_async()`.

Six queues. The four `heavy-*` queues replace what used to be a single `heavy` queue — split by model footprint so a queue's containers are sized for exactly what runs on them, and so live traffic can never queue behind backfill/refine/tag (see commit history around 2026-07-25 for the split rationale — the old single queue carried 6 of 7 pipeline stages plus every backfill payload task with no priority separation, and any process that ever touched a refine job permanently carried the ~2GB zero-shot ensemble even when its next task needed no models at all):
- `default` — light I/O (fetch, stream collectors, stage dispatch, `route`) — 4 workers
- `heavy-live` — live traffic only: `analyze` + `annotate` pipeline stages. Loads MiniLM + NER + FinBERT + MarianMT + zero-shot primary (`deberta-v3-base-zeroshot-v2.0`) — `analyze`'s model use is a strict subset of `annotate`'s. One `--pool=prefork` worker at `--concurrency=2` (`celery -A app worker -Q heavy-live --concurrency=2`).
- `heavy-backfill` — backfill/deferred annotate (`annotate_deferred_batch_task`, `backfill_day_chunk_task`) — same handler and model set as `heavy-live`'s annotate half, isolated purely for throughput so a large reprocess/backfill run can't delay live annotate. One `--pool=prefork` worker at `--concurrency=4` (bumped from 2, see `docker-compose.yml`'s 2026-07-25/26 tuning comments).
- `heavy-refine` — the `refine` pipeline stage + `heal_refine_batch_task`. Loads MiniLM + the full zero-shot ensemble (`deberta-v3-base-zeroshot-v2.0` + `bge-m3-zeroshot-v2.0`) — never NER/FinBERT/MarianMT. One `--pool=prefork` worker at `--concurrency=1` (tuned down from 2 on 2026-07-27 to make room for `heavy-backfill`'s bump within the same host's CPU/memory budget — see `docker-compose.yml`).
- `heavy-embed` — the `aggregate` + `tag` pipeline stages, plus every dispatcher that only ever fans out `aggregate_history_window_task` (`aggregate_history_task`, the debounced per-window aggregate trigger in `services/workflow/events.py`, `reprocess_corpus_task`'s re-aggregate step, `advance_priority_backfill_task`'s aggregate sweep) and `aggregate_full_task`. MiniLM only — the cheapest queue by far. One `--pool=prefork` worker at `--concurrency=1`.
- `bulk` — long one-shot jobs and pure dispatchers, 1 worker. Two different shapes share this queue: (1) jobs with no NLP-model footprint that run to completion here (price backfills, LightGBM training/inference) — genuinely long-running but never touch any `heavy-*` model stack, so they're safe at `bulk`'s tighter memory cap; (2) pure dispatchers that select records and fan work out to the appropriate `heavy-*` queue rather than processing inline — the historical-article backfill dispatcher (per-day-chunk fetch/save/annotate runs on `heavy-backfill`, bounded to ~10min per chunk), the historical-aggregate dispatcher (per-window clustering/tagging runs on `heavy-embed`), and `reprocess_corpus_task` (the single re-processing walker — walks a range week by week, default the whole corpus, and re-dispatches the on-prem annotate pass to `heavy-backfill`/refine judge to `heavy-refine` for the rows named by `scope`: `deferred` = never-annotated backfill, `unfinished` = anything stuck at `fetched`/`refine` plus a refine+re-aggregate pass, `everything` = all rows incl. terminal `annotated`/`refined` to roll out a classifier/taxonomy change; optional `rehydrate=True` re-fetches bodies first, `deferred` honours `limit`; a manual repair tool, no cron entry, driven by the dashboard's "Re-process articles" card or `manage.py run_task reprocess_corpus_task scope=deferred --sync`). Any new `bulk` task that would load one of the `heavy-*` NLP models belongs in category (2), not (1).

`services/task_registry.py`'s `HEAVY_TASK_QUEUES` maps each non-stage NLP/LLM task to its queue (`refresh_topics_task`/`discover_topics_task`/`generate_newsletter_task`/`aggregate_full_task` → `heavy-embed`); `queue_for_task()` is what `manage.py run_task` and the dashboard's one-click triggers both read, so a task can't drift onto a different queue in one caller and not the other.

**The pipeline is a stage registry, not a set of per-step tasks.** `services/stages.py` declares each pull-based stage (fetch → {analyze | annotate → refine} → aggregate → tag → route) with its selection predicate, handler, chunk size, queue, and cadence. `analyze` and `annotate` both consume `stage='fetched'` articles but partition disjointly — `analyze` claims only articles fetched within `LIVE_ANALYZE_FRESHNESS_HOURS`, `annotate` claims everything else (backfill-tagged, or aged out of that window) — so an article always lands in exactly one, never both, and never neither. `Article.stage` (`fetched → annotated | refine → refined`) is the stored pipeline-position field the predicates filter on; `analyze` and `annotate` both terminate confident output at `'annotated'`. Geocoding is not a stage — it runs inline in `analyze`/`annotate` (a local `geonamescache` lookup in `services/processing/geocode.py`). Exactly two Celery tasks execute all of them:
- `pipeline_tick_task` (cron, every 10 min) — dispatches every enabled stage that is due and has pending work
- `run_stage_chunk_task(stage_name, ids)` — the only fan-out worker

`dispatch_stage_task(stage_name)` force-dispatches one stage (admin buttons, manual repair). The dashboard's coverage table reads `Stage.pending_count`; the dispatcher selects with `Stage.pending_ids`. Both derive from the same base queryset per stage, but the count is deliberately the looser of the two — it's a cheap DB-side count, while `pending_ids` applies the precise per-stage exclusions in Python (`_analyze_ids` drops backfill-tagged rows; `_tag_pending_ids` filters through `event_needs_tagging()`). So the coverage number is an upper bound on what a tick will actually claim, not an exact prediction of it. Time-of-day jobs (topics, newsletter, forecast, maintenance) remain standalone crontab tasks.

The crontab (`api/crontab`, run by supercronic in the `api` container) dispatches everything via `manage.py run_task <task_name>`. To manually trigger any cron job locally: `python manage.py run_task <task_name> --sync`; to force one stage: `python manage.py run_task dispatch_stage_task stage_name=annotate --sync`.

Manual/CLI entry points (`manage.py fetch_data`, `manage.py process_articles`) select work through the SAME predicates the dispatcher uses (`services/stages.py::select_ids` / `fetch_source`) rather than keeping their own selection logic — so a manual run can't select a different set of records than the pipeline would.

### Pipeline flow

```
pipeline_tick_task (every 10m) — dispatches due stages from services/stages.py:
  fetch     (10m, default)        — per-source cursor (Source.last_fetched_at), RSS + title dedup
  analyze   (3h, heavy-live)      — chunks of 8; full cloud-LLM analysis (analyzer.py via
                                    LLM_ROUTES['analyzer_lite']) for articles fetched within
                                    LIVE_ANALYZE_FRESHNESS_HOURS (6h) — live traffic only,
                                    gated by LIVE_LLM_ENABLED. Same output fields as annotate
                                    (category/sub/geo/intensity/EN summary) plus local
                                    VADER/FinBERT/MarianMT/importance, unchanged. Terminal on
                                    success (stage='annotated' — same value annotate uses, so
                                    nothing downstream cares which analyzer produced it). A
                                    failed/skipped analysis leaves stage='fetched'; anything
                                    that ages past the freshness window falls through to
                                    annotate below instead of being stranded.
  annotate  (30m, heavy-live)     — chunks of 16; 100% on-prem NLP (annotator.py):
                                    zero-shot NLI category classification (primary, one
                                    fast model) + prototype-cosine sub-category within it
                                    (+ entailment confidence),
                                    NER→gazetteer geo, rule intensity, importance
                                    (rules base + weights/corroboration/floors), VADER,
                                    FinBERT, extractive EN summary, MarianMT AR (non-lite)
                                    — handles all historical/backfill volume (cheap, no rate
                                    limits) plus any live article analyze didn't reach in time
                                    — advances Article.stage → 'annotated' (confident)
                                      or 'refine' (low-confidence, queued for the judge)
                                    — a failed annotation leaves stage='fetched' so the
                                      stage retries it (no separate repair stage)
  refine    (60m, heavy-refine)   — second-opinion judge over stage='refine' articles —
                                    i.e. historical/backfill articles annotate flagged
                                    low-confidence; live articles never reach this stage
                                    (refiner.py; provider = REFINE_PROVIDER: zeroshot
                                    default / ollama JSON-schema / cloud LLM / off)
                                    — re-judges category/sub/geo/intensity; stage →
                                      'refined' + refined_on; failed verdicts retry
  aggregate (30m, heavy-embed)    — singleton: cluster + upsert Events, routes inline;
                                    trailing AGGREGATE_LIVE_WINDOW_HOURS (72h) per tick.
                                    Repair safety net only, not the primary path new
                                    events appear through — see the trigger note below.
  tag       (60m, heavy-embed)    — EmbeddingTopicMatcher chunks of 10 (local — no LLM)
  route     (6h, default)         — repair only: events that missed inline routing
aggregate_full_task (daily 01:00, heavy-embed) — full 168h aggregate sweep, so multi-day
  events that age past the live 72h window still re-aggregate
discover_topics_task (daily 05:00, LLM)
refresh_topics_task (daily 04:00, WikipediaCurrentEventsAdapter + LLM enrichment)
generate_newsletter_task (daily 06:00, LLM)
pipeline_health_task (every 30m) — freshness/staleness report, persisted to Redis and
  rendered on /admin/dashboard/'s Health section (see Admin below)
```

Aggregation is event-driven, not timer-driven: `annotate_articles`/`refine_articles`
(`services/workflow/articles.py`) call `trigger_aggregate_for_articles`
(`services/workflow/events.py`) as soon as a chunk finishes, which schedules a
debounced `aggregate_history_window_task` for each `CLUSTER_DATE_WINDOW_DAYS`
window the chunk touched (90s debounce for live articles, 900s for
backfill-origin ones — backfill dispatch isn't date-local batch-to-batch, so a
short debounce would repeatedly lapse and re-cluster the same window). This is
what makes historical/backfill annotation actually produce Events without a
separate manual aggregate step — the periodic `aggregate` stage above and the
daily `aggregate_full_task` sweep only ever reach a trailing 72h/168h window,
nowhere near enough for a 600-day backfill.

Stream tasks run independently: prices (5m), earthquakes (5m), forex (15m). Each saves to MongoDB and publishes to a Redis SSE channel (`sse:prices`, `sse:earthquakes`). A stream's `fetch()`/`save()` failure propagates out of `BaseStream.run()` so the task fails visibly (TaskRun status) instead of reporting a silent 0.

### LLM routing

`get_llm_service(role)` in `services/llm/__init__.py` reads `settings.LLM_ROUTES[role]` (a list of provider names) and tries each in order on failure. Providers: `groq`, `cerebras`, `mistral`, `openrouter`, `ollama_medium/large`. Strip code fences before `json.loads()` — always use `services.llm.strip_code_fences()`.

Historical/backfill volume runs on local CPU models rather than the LLM — cheaper, faster, and no rate limits; live traffic gets a full cloud-LLM pass instead (see the `analyze` stage above), since its low volume actually fits within free-tier rate limits and buys meaningfully better quality. When touching these areas, prefer extending the local model over adding LLM calls to the (much higher-volume) historical/backfill path:

| Task | Historical/backfill (local) | Live (`analyze` stage, cloud LLM) | Module |
| ---- | ---------------------------- | ---------------------------------- | ------ |
| Article `category`/`sub_category`/geo/`intensity` | **Category**: zero-shot NLI entailment (primary — the single fast `deberta-v3-base-zeroshot-v2.0`; "what the story is *about*", not prototype word-overlap) with post-hoc evidence gates, in `refiner.classify_zeroshot(single=True)`. **Sub-category**: prototype-cosine (`best_sub`, same MiniLM as clustering) *within* the chosen category. **Geo**: pretrained NER (`wikineural`) → gazetteer geocode + demonym/country fallback. **Intensity**: rule-based. Refine stage re-judges low-margin rows with the full zeroshot ensemble. | `analyzer.py` via `LLM_ROUTES['analyzer_lite']` — one batched prompt per chunk | `services/processing/annotator.py` + `refiner.py` (`classify_zeroshot`/labels/gates in `refiner.py`; sub-category prototypes + intensity priors in `taxonomy.py`; gazetteer/aliases/demonyms in `geocode.py`) / `analyzer.py` |
| Article importance scoring | Intensity→1–10 rules base + weight/corroboration/floors (`importance_source='rules'`) | Same rules base + post-processing, fed by the LLM's intensity instead | `services/scoring/__init__.py::ImportanceScorer` |
| Article sentiment | VADER (rule-based) — same for both paths | | `services/processing/vader.py` |
| Arabic translation | `Helsinki-NLP/opus-mt-en-ar` (MarianMT) — same for both paths | | `services/translation/` |
| Event → topic tagging | sentence-transformer cosine similarity (`paraphrase-multilingual-MiniLM-L12-v2`, same model as clustering) | | `services/topics/matcher.py::EmbeddingTopicMatcher` |
| Event → market-symbol routing | Deterministic weighted rules (category/sub-category/country/sentiment) | | `services/forecasting/routing.py` |

`LIVE_ANALYZE_FRESHNESS_HOURS` (`services/stages.py`, default 6h) is what makes an article "live" for routing purposes: fetched within that window AND not backfill-tagged → `analyze`; everything else (backfill, or aged past the window) → `annotate`. `REFINE_PROVIDER` selects the refine stage's judge over annotate's low-confidence *historical* output only (live articles never reach refine): `'zeroshot'` (default, on-prem), `'ollama'` (local LLM, JSON-schema constrained via `services/llm get_provider('ollama_medium')`), `'cloud'` (`analyzer_lite` route, same client `analyze` uses — also refreshes the abstractive EN summary), or `'off'`. Per-model opt-outs: `NER_ENABLED`/`ZEROSHOT_ENABLED` env vars. Evaluate against live source data with `manage.py eval_analyzer [--refine]` + the `analyzer-eval` Claude skill.

Still LLM-driven (free-form generation, low volume): topic description/keyword enrichment + discovery (`services/workflow/topics.py`) and the daily newsletter (`services/newsletter/generator.py`).

### Django/MongoDB notes

- All models use `django_mongodb_backend`; `DEFAULT_AUTO_FIELD = ObjectIdAutoField`.
- Never use `__date` ORM lookup — use explicit datetime range filters.
- `Article.article_ids` stores string UUIDs; convert with `uuid.UUID()` before ORM filter.
- Migrations are centralized in `api/migrations/`; all apps map to it via `MIGRATION_MODULES`.

### Frontend

React 19 + Vite SPA at `ui/`. All files are `.tsx`/`.ts` — never `.jsx`/`.js`.

- All user-visible strings go through `useLanguage()` → `t.key`; strings defined in `src/i18n/strings.ts` (en + ar). Never hardcode English text in components.
- API base URLs are relative (no hardcoded host) to avoid mixed-content SSE issues.
- SSE handled by `src/hooks/useSSE.ts` (auto-reconnects).
- Every page component calls `useDocumentTitle()`.
- UI components use shadcn/ui + Tailwind CSS v4.

### Admin

- Django admin at `/admin/`; custom operations dashboard at `/admin/dashboard/` (`core/admin_dashboard/` — `views.py` renders the page, `panels.py` holds the read-only per-section collectors run concurrently on threads, `actions.py` holds every POST mutation; read and write never call each other) (pipeline status, manual triggers, per-queue queued/running/failed counts + broker depth from `TaskRun`, a Health section rendering the last `pipeline_health_task` report — per-stage staleness, stream freshness, current-topics count). Individual tasks — args, result, status, retries, error/traceback — are browsable at `/admin/core/taskrun/`. Flower (live Celery worker/task ground truth — TaskRun rows are best-effort history and can go stale if a worker is killed) runs as its own compose service with no published port, proxied at `/flower/` behind staff auth (`app/views.py` via django-proxy).
