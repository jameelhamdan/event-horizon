"""Task functions for the ingestion and aggregation pipeline.

These are Celery tasks (@shared_task) enqueued via services.queue.enqueue.
Calling one directly as a plain function (func(**kwargs)) still runs it
synchronously in-process — used by run_task.py --sync and TASK_QUEUE_ENABLED=False.

The pull-based pipeline (fetch → {analyze | annotate → refine} → aggregate → tag → route) is
NOT a set of per-step tasks anymore — it's declared in
services/stages.py and executed by exactly two tasks here:
pipeline_tick_task (cron, dispatches due stages) and run_stage_chunk_task
(the only fan-out worker). Everything else in this module is either
genuinely scheduled (dailies, maintenance, forecasting) or one-shot
(backfills, bootstrap).
"""

import functools
import logging
import time
from datetime import datetime, timedelta, timezone as dt_timezone

from celery import shared_task

from services.workflow import (
    annotate_articles,
    refresh_topics,
    retroactive_tag_topic,
    discover_topics_from_events,
)

logger = logging.getLogger(__name__)


def _log_task(func):
    """Log a task's start, duration, and outcome (result or exception).

    TaskRun already tracks status in the DB; this just gives operators tailing
    logs a live duration signal.
    """
    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        name = func.__name__
        t0 = time.monotonic()
        logger.info('[task] %s starting args=%r kwargs=%r', name, args, kwargs)
        try:
            result = func(*args, **kwargs)
        except Exception:
            logger.exception('[task] %s FAILED after %.1fs', name, time.monotonic() - t0)
            raise
        logger.info('[task] %s done in %.1fs -> %r', name, time.monotonic() - t0, result)
        return result
    return wrapper

# Retry policy for tasks fanned out from a dispatcher — declared on the task
# itself (Celery convention), not passed in at the enqueue() call site.
_RETRY_KW = dict(autoretry_for=(Exception,), retry_backoff=True, retry_kwargs={'max_retries': 3})

BOOTSTRAP_ARTICLE_YEARS = 1

# One backfill_day_chunk_task covers one day × this many sources — sized to stay
# inside the heavy-backfill queue's time limit. The deadline below is a wall-clock
# cutoff passed into HistoricalBackfillService so the task exits cleanly with
# partial results instead of relying on Celery's SIGKILL.
BACKFILL_CHUNK_SIZE = 3
BACKFILL_CHUNK_DEADLINE_SECONDS = 480
# Backfill resume checkpoints (Redis SET) expire after this long — an abandoned
# backfill's checkpoint shouldn't live in Redis forever (mirrors the source
# timeout blocklist and LLM debounce keys, which also always carry a TTL).
BACKFILL_CHECKPOINT_TTL_SECONDS = 30 * 24 * 3600


# ── The pipeline: two tasks, all stages ──────────────────────────────────────
# Stage definitions (selection, chunking, cadence, queue) live in
# services/stages.py — see its module docstring. The tick is the only
# scheduler entry point; the chunk task is the only fan-out worker.

@shared_task
@_log_task
def pipeline_tick_task(force: bool = False) -> dict:
    """One scheduler tick: dispatch every enabled stage that is due and has
    pending work (cron: every 10 min). force=True skips the per-stage cadence
    gates — used by the admin dashboard's "Run pipeline" button.
    Returns {stage_name: jobs_enqueued}."""
    from services.stages import run_due_stages
    return run_due_stages(force=force)


@shared_task
@_log_task
def dispatch_stage_task(stage_name: str, force: bool = True) -> int:
    """Dispatch a single stage by name (admin buttons / manual repair).
    Returns jobs enqueued."""
    from services.stages import dispatch_stage
    return dispatch_stage(stage_name, force=force)


@shared_task(**_RETRY_KW)
@_log_task
def run_stage_chunk_task(stage_name: str, ids: list | None = None) -> int:
    """Execute one chunk (or a singleton run) of a pipeline stage. Idempotent —
    every stage handler tolerates re-runs on the same ids."""
    from services.stages import run_chunk
    return run_chunk(stage_name, ids)


# ── Configurationless first-load bootstrap ───────────────────────────────────────

@shared_task
def bootstrap_initial_data_task(force: bool = False) -> int:
    """One-time, idempotent first-load backfill so deployment is configurationless.

    Enqueues full price history + weighted per-day article backfill for every enabled
    RSS source, then trains/runs the forecast. Guarded by a persisted cache flag and a
    PriceBar-presence heuristic so it runs exactly once. Trigger manually or via admin dashboard.
    """
    import logging
    from django.conf import settings
    from core import models as core_models
    from services.cache import KEY_BOOTSTRAP_INITIAL_DATA_DONE, cache_get, cache_set
    from services.queue import enqueue, enqueue_bulk

    log = logging.getLogger(__name__)
    if not force:
        if cache_get(KEY_BOOTSTRAP_INITIAL_DATA_DONE):
            return 0
        if core_models.PriceBar.objects.exists():
            cache_set(KEY_BOOTSTRAP_INITIAL_DATA_DONE, True, timeout=None)
            return 0

    now = datetime.now(dt_timezone.utc)
    start = now - timedelta(days=365 * BOOTSTRAP_ARTICLE_YEARS)

    # Long one-shot seeds go on the bulk queue so they don't block the live pipeline.
    enqueue_bulk(backfill_prices_task, years=10)
    # source_code=None (wikipedia + all enabled RSS sources), top_n=None → each
    # source's per-day cap derives from its weight (2–6 by priority; 25 for
    # wikipedia). backfill_history_task does one bounded preflight probe per
    # source, then pure enqueueing (see its docstring) — no job_timeout=-1
    # needed on the bulk queue.
    enqueue(backfill_history_task, start, now, None, queue='bulk')
    if settings.FORECAST_ENABLED:
        enqueue_bulk(train_forecast_model_task)
        enqueue_bulk(run_forecast_task)
    # Surface the backfilled range as Events (the live aggregate stage's 168h
    # lookback can never reach it). Bulk is a 1-worker FIFO queue, so this runs
    # after the price backfill + forecast training above — by then heavy-backfill
    # has usually drained the backfill day-chunks. Best-effort ordering only
    # (bulk can't await heavy-backfill): aggregate_history_task is idempotent, so
    # any articles processed after it ran are picked up by re-running it
    # (manage.py run_task aggregate_history_task start_date=... end_date=...).
    enqueue_bulk(aggregate_history_task, start, now)

    cache_set(KEY_BOOTSTRAP_INITIAL_DATA_DONE, True, timeout=None)
    log.info('[bootstrap] initial data backfill enqueued (article window %dy)', BOOTSTRAP_ARTICLE_YEARS)
    return 1


# ── Topic tasks ────────────────────────────────────────────────────────────────

@shared_task
@_log_task
def refresh_topics_task() -> int:
    return refresh_topics()


@shared_task
@_log_task
def retroactive_tag_topic_task(slug: str, lookback_hours: int = 72) -> int:
    return retroactive_tag_topic(slug=slug, lookback_hours=lookback_hours)


@shared_task
@_log_task
def discover_topics_task(hours: int = 6) -> int:
    return discover_topics_from_events(hours=hours)


@shared_task
@_log_task
def aggregate_full_task() -> int:
    """Daily full-window aggregate sweep. The live 'aggregate' stage clusters only
    the trailing AGGREGATE_LIVE_WINDOW_HOURS (72h) each tick; this re-runs
    aggregate_events over the full EVENT_STAGE_WINDOW_HOURS (168h) once a day so
    multi-day events whose articles span >72h still re-aggregate after aging past
    the live window. Idempotent (upsert keyed on location/category/day), routes
    inline. Returns created+updated."""
    from services.stages import EVENT_STAGE_WINDOW_HOURS
    from services.workflow import aggregate_events
    created, updated = aggregate_events(hours=EVENT_STAGE_WINDOW_HOURS)
    return created + updated


# ── LLM maintenance ──────────────────────────────────────────────────────────────

@shared_task
def refresh_openrouter_models_task() -> dict:
    """Discover currently-available free OpenRouter models and cache the top picks.

    Free-model availability fluctuates (deprecations, rate limits, reasoning leaks),
    so this probes the roster daily and caches the working models in Redis for the
    LLM layer to use. No-ops unless OPENROUTER_DYNAMIC_MODELS is enabled.
    """
    from django.conf import settings
    if not getattr(settings, 'OPENROUTER_DYNAMIC_MODELS', False):
        return {'enabled': False, 'models': []}
    from services.llm import discovery
    models = discovery.refresh()
    return {'enabled': True, 'count': len(models), 'models': models}


# ── Stream tasks ───────────────────────────────────────────────────────────────

# Stream name → settings flag that gates it (checked at run time too, so a
# stray enqueue of a disabled stream is still a no-op).
_STREAM_FLAGS = {
    'prices': 'STREAM_PRICES_ENABLED',
    'notam': 'STREAM_NOTAM_ENABLED',
    'earthquakes': 'STREAM_EARTHQUAKE_ENABLED',
    'forex': 'STREAM_FOREX_ENABLED',
}


@shared_task
def run_stream_task(name: str) -> int:
    """Run one stream collector by name ('prices' | 'notam' | 'earthquakes' |
    'forex') — replaces the four identical per-stream wrapper tasks."""
    from django.conf import settings
    flag = _STREAM_FLAGS[name]
    if not getattr(settings, flag, False):
        return 0
    from services.streams import run_stream
    return run_stream(name)


# ── Health monitoring ────────────────────────────────────────────────────────────

@shared_task
def pipeline_health_task() -> dict:
    """Warn when pipeline outputs go stale: no fetched articles, stale stream data,
    zero current topics (the Wikipedia scraper likely broke), stalled stages, or
    an LLM provider outage. Warnings go to logs; the full report is also persisted
    to Redis and rendered on the admin dashboard's Health section.
    """
    import logging
    from django.conf import settings
    from core import models as core_models

    log = logging.getLogger('pipeline.health')
    now = datetime.now(dt_timezone.utc)
    report: dict = {}

    def _aware(dt):
        return dt.replace(tzinfo=dt_timezone.utc) if dt and dt.tzinfo is None else dt

    def _check_stale(model, field, minutes, label):
        latest = _aware(model.objects.order_by(f'-{field}').values_list(field, flat=True).first())
        ok = latest is not None and latest >= now - timedelta(minutes=minutes)
        report[label] = {'latest': latest.isoformat() if latest else None, 'ok': ok}
        if not ok:
            log.warning('[health] %s stale — latest=%s (threshold=%dm)', label, latest, minutes)

    _check_stale(core_models.Article, 'created_on', 180, 'articles')
    if settings.STREAM_PRICES_ENABLED:
        _check_stale(core_models.PriceTick, 'occurred_at', 60, 'prices')
    if settings.STREAM_EARTHQUAKE_ENABLED:
        _check_stale(core_models.EarthquakeRecord, 'occurred_at', 360, 'earthquakes')

    # Wikipedia is the only topic source — zero current topics ⇒ likely broken.
    current_topics = core_models.Topic.objects.filter(is_current=True).count()
    report['current_topics'] = current_topics
    if current_topics == 0:
        log.warning('[health] zero current topics — the Wikipedia topic source may be broken')

    # Stage staleness: pending work piling up while the tick hasn't dispatched
    # the stage in 3× its cadence means the tick/queue is stuck, not just slow.
    from services.stages import REGISTRY, last_dispatched_at
    stages_report = {}
    for stage in REGISTRY.values():
        if not stage.enabled():
            continue
        pending = stage.pending_count()
        last = last_dispatched_at(stage)
        stale = (
            pending > 0
            and last is not None
            and last < now - timedelta(minutes=3 * stage.every_minutes)
        )
        stages_report[stage.name] = {
            'pending': pending,
            'last_dispatch': last.isoformat() if last else None,
            'ok': not stale,
        }
        if stale:
            log.warning(
                '[health] stage %r stale — %d pending, last dispatched %s (cadence %dm)',
                stage.name, pending, last, stage.every_minutes,
            )
    report['stages'] = stages_report

    # LLM provider health: a provider still being attempted but with no recent
    # success is an upstream outage. Uses the per-provider Redis call stats
    # written by services.llm._record_llm_call.
    window_h = getattr(settings, 'LLM_PROVIDER_HEALTH_WINDOW_HOURS', 3)
    providers_report: dict = {}
    try:
        from services.cache import get_redis_client, key_llm_req_stat
        rc = get_redis_client(write=False)

        provider_names: set[str] = set()
        for route in settings.LLM_ROUTES.values():
            provider_names.update([route] if isinstance(route, str) else route)

        def _ts(provider, field):
            raw = rc.get(key_llm_req_stat(provider, field))
            return datetime.fromtimestamp(int(raw), tz=dt_timezone.utc) if raw else None

        cutoff = now - timedelta(hours=window_h)
        for provider in sorted(provider_names):
            err = int(rc.get(key_llm_req_stat(provider, 'err')) or 0)
            last_ok = _ts(provider, 'last_ok')
            last_err = _ts(provider, 'last_err')
            # Attempted recently (last_err within window) but no success within
            # window (last_ok missing or stale) ⇒ upstream outage.
            attempted = last_err is not None and last_err >= cutoff
            succeeded = last_ok is not None and last_ok >= cutoff
            unhealthy = attempted and not succeeded
            providers_report[provider] = {
                'err_total': err,
                'last_ok': last_ok.isoformat() if last_ok else None,
                'last_err': last_err.isoformat() if last_err else None,
                'ok': not unhealthy,
            }
            if unhealthy:
                log.warning(
                    '[health] LLM provider %r unhealthy — no success in %dh, '
                    'last_ok=%s, last_err=%s',
                    provider, window_h, last_ok, last_err,
                )
    except Exception:  # noqa: BLE001 — no Redis in dev; skip provider health
        log.debug('[health] LLM provider health check skipped (no Redis)')
    report['providers'] = providers_report

    # Sweep TaskRun rows orphaned by killed workers (no signal fires on a
    # SIGKILL, so the row would stay 'running' forever) — see queue.py.
    from services.queue import reap_stale_task_runs
    report['task_runs_reaped'] = reap_stale_task_runs()

    from services.cache import KEY_PIPELINE_HEALTH_LAST, cache_set
    try:
        cache_set(KEY_PIPELINE_HEALTH_LAST, {'at': now.isoformat(), 'report': report}, timeout=None)
    except Exception:  # noqa: BLE001 — no Redis in dev; the report itself still returns
        log.exception('[health] failed to persist health report')

    return report


# ── Backfill tasks ─────────────────────────────────────────────────────────────

def _weighted_top_n(weight: float | None, lo: int = 2, hi: int = 6) -> int:
    """Map a Source.weight (0.1–2.0 credibility multiplier) to a per-day article cap.

    Higher-priority sources keep more articles per day. weight 0.1 → ``lo``,
    1.0 → ~4, 2.0 → ``hi``. Reuses the existing credibility signal so backfill
    volume tracks source priority with no extra config.
    """
    if weight is not None and weight == 0:
        return 0  # weight=0 means suppressed — skip backfill entirely
    w = 1.0 if weight is None else min(max(weight, 0.1), 2.0)
    return round(lo + (w - 0.1) / 1.9 * (hi - lo))


@shared_task
def backfill_history_task(
    start_date: datetime,
    end_date: datetime,
    source_code: str | None = None,
    top_n: int | None = None,
    delay_seconds: float = 0.5,
    dry_run: bool = False,
    resume: bool = False,
    progress=None,
    skip_preflight: bool = False,
) -> dict:
    """
    Dispatcher: enumerate every (day, source-chunk) pair covering
    [start_date, end_date) across one or all enabled RSS sources, and enqueue
    one backfill_day_chunk_task per pair. Does no fetching/saving/processing
    itself — see services/data/historical.py's module docstring for why that
    work is chunked onto bounded heavy-backfill workers instead.

    ``start_date`` / ``end_date`` accept either ``datetime`` objects or
    ``YYYY-MM-DD`` strings (the latter so the task is trivially enqueueable).
    ``source_code=None`` backfills every enabled RSS source; pass a code to
    restrict to one source. ``top_n=None`` derives the per-source-per-day cap
    from each source's ``weight`` (2–6 by priority); pass an int to override.
    ``resume`` skips (day, source) pairs already recorded in the Redis
    checkpoint set (see services.cache.key_backfill_checkpoint). Checkpoints
    are per source-day and only written for source-days whose fetch actually
    ran (see backfill_day_chunk_task) — days a source spent blocklisted stay
    un-checkpointed, so a --resume rerun recovers them.
    ``progress`` is an optional ``callable(dict)`` — only invoked when a chunk
    actually runs synchronously in this same call (TASK_QUEUE_ENABLED=False,
    where enqueue() returns the chunk task's result directly); skipped when a
    chunk is genuinely queued, since its outcome isn't known yet.

    Before dispatching, each candidate source gets one cheap preflight probe
    (``probe_source_has_sitemap_entries`` — a single wide-window sitemap fetch)
    so a misconfigured source (wrong domain, dead sitemap) is dropped from the
    whole run up front instead of burning every (day × chunk) pair in the
    requested range on a source that's going to return empty every single
    time. Pass ``skip_preflight=True`` to force-dispatch a source anyway (e.g.
    while debugging the probe itself). Sources dropped this way are reported
    under ``skipped_sources`` rather than silently disappearing.

    The preflight probe means this dispatcher does blocking HTTP per source
    before enqueueing anything — only safe on the ``bulk`` queue (long one-shot
    jobs, 1 worker), not on a queue sized for fast/non-blocking work.

    Returns {'days': int, 'sources': int, 'chunks_dispatched': int, 'skipped_sources': list[str]}.
    """
    import core.models as m
    from services.cache import key_backfill_checkpoint, redis_set_members
    from services.data.historical import iter_days, probe_source
    from services.data.wikipedia import WIKIPEDIA_SOURCE_CODE, ensure_wikipedia_source
    from services.queue import enqueue

    start_date = _parse_backfill_date(start_date)
    end_date = _parse_backfill_date(end_date)

    if source_code == WIKIPEDIA_SOURCE_CODE:
        sources = [ensure_wikipedia_source()]
    elif source_code:
        sources = [m.Source.objects.get(code=source_code)]
    else:
        # Wikipedia Current Events is the primary discovery path (curated
        # per-day importance — see services/data/wikipedia.py); per-publisher
        # sitemap sources supplement it. The wiki Source is is_enabled=False
        # (backfill-only), so it must be included explicitly.
        sources = [ensure_wikipedia_source()] + list(
            m.Source.objects.filter(type=m.SourceType.RSS, is_enabled=True).order_by('code')
        )

    skipped_sources: list[str] = []
    if not skip_preflight and not dry_run:
        verified = []
        for source in sources:
            if probe_source(source):
                verified.append(source)
            else:
                skipped_sources.append(source.code)
                logger.warning(
                    '[backfill] source=%r: preflight found no entries in its recent '
                    'window — dropping from this run (pass skip_preflight=True to force)',
                    source.code,
                )
        sources = verified
    source_codes = [s.code for s in sources]

    checkpoint_key = key_backfill_checkpoint(str(start_date.date()), str(end_date.date()))
    done: set[str] = set()
    if resume:
        try:
            done = redis_set_members(checkpoint_key)
        except Exception:
            logger.exception('[backfill] failed to read resume checkpoint — dispatching everything')

    total_days = dispatched = 0
    for day_start, day_end in iter_days(start_date, end_date):
        total_days += 1
        day_iso = day_start.date().isoformat()
        # Checkpoint members are '{day_iso}:{source_code}' — per source-day, so a
        # --resume rerun re-dispatches exactly the source-days that never actually
        # ran (blocked/errored/deadline), even if the enabled-source set or chunk
        # boundaries changed since the interrupted run.
        pending = [c for c in source_codes if not (resume and f'{day_iso}:{c}' in done)]
        # The wiki source gets a chunk of its own: a day yields ~25 curated
        # events (each with a body fetch + possible Wayback fallback) — a full
        # chunk's workload by itself, and grouping it with sitemap sources
        # would routinely blow the chunk deadline.
        chunks = [[c] for c in pending if c == WIKIPEDIA_SOURCE_CODE]
        rest = [c for c in pending if c != WIKIPEDIA_SOURCE_CODE]
        chunks += [rest[i:i + BACKFILL_CHUNK_SIZE] for i in range(0, len(rest), BACKFILL_CHUNK_SIZE)]
        for chunk in chunks:
            result = enqueue(
                backfill_day_chunk_task, day_start, day_end, chunk, top_n, dry_run,
                checkpoint_key, delay_seconds,
                queue='heavy-backfill',
            )
            dispatched += 1
            if progress is not None and isinstance(result, dict):
                progress(result)

    summary = {
        'days': total_days, 'sources': len(sources), 'chunks_dispatched': dispatched,
        'skipped_sources': skipped_sources,
    }
    logger.info('backfill_history_task dispatched: %s', summary)
    return summary


@shared_task
@_log_task
def aggregate_history_task(
    start_date: datetime,
    end_date: datetime,
    window_days: int = 30,
    tag: bool = True,
) -> dict:
    """Dispatcher: enumerate clustering-grid-aligned windows covering
    [start_date, end_date) (services.workflow.events.iter_aggregate_windows)
    and enqueue one aggregate_history_window_task per window. Does no
    clustering/tagging itself — that's NLP work (embedding models) and
    belongs on the heavy-embed queue, not this bulk-queue orchestrator.

    The live 'aggregate' stage only looks back EVENT_STAGE_WINDOW_HOURS (168h),
    so articles saved by backfill_history_task would otherwise never form
    Events (and never appear on the map). Run this AFTER a backfill's
    day-chunks have finished processing (the dispatcher can't await them):
        python manage.py run_task aggregate_history_task \\
            start_date=2021-07-01 end_date=2026-07-01 --sync

    Returns {'windows', 'windows_dispatched'}.
    """
    from services.queue import enqueue
    from services.workflow.events import iter_aggregate_windows

    start_date = _parse_backfill_date(start_date)
    end_date = _parse_backfill_date(end_date)

    windows = 0
    for w_start, w_end in iter_aggregate_windows(start_date, end_date, window_days=window_days):
        windows += 1
        enqueue(aggregate_history_window_task, w_start, w_end, tag, queue='heavy-embed')

    logger.info('aggregate_history_task dispatched %d window(s)', windows)
    return {'windows': windows, 'windows_dispatched': windows}


@shared_task(**_RETRY_KW)
def aggregate_history_window_task(w_start: datetime, w_end: datetime, tag: bool = True) -> dict:
    """Worker half of the historical-aggregate dispatcher: cluster one window's
    articles into Events (services.workflow.aggregate_events — same function
    and upsert semantics the live 'aggregate' stage uses) and topic-tag
    whatever it created/updated. Runs on the heavy-embed queue, same as the
    live aggregate/tag stages, since all three only load embedding models.

    Returns {'created', 'updated', 'tagged'}.
    """
    from core import models as m
    from services.workflow import _needs_tagging, aggregate_events, tag_events_by_ids

    created, updated = aggregate_events(start=w_start, end=w_end)

    tagged = 0
    if tag and (created or updated):
        qs = m.Event.objects.filter(started_at__gte=w_start, started_at__lt=w_end).only('pk', 'topics', 'topics_source')
        ids = [e.pk for e in qs if _needs_tagging(e.topics) or e.topics_source == 'keyword']
        if ids:
            tagged = tag_events_by_ids(ids)

    logger.info(
        '[aggregate-history] window %s → %s: created=%d updated=%d tagged=%d',
        w_start.date(), w_end.date(), created, updated, tagged,
    )
    return {'created': created, 'updated': updated, 'tagged': tagged}


# Source-day outcomes that count as "done" for resume checkpointing — the fetch
# actually ran to a final answer. 'blocked'/'error'/'deadline' stay
# un-checkpointed so a --resume rerun retries them; 'suppressed' (weight=0) is
# deliberate but reversible, so it also stays eligible.
_CHECKPOINTABLE_OUTCOMES = frozenset({'fetched', 'empty'})


@shared_task(**_RETRY_KW)
def backfill_day_chunk_task(
    day_start: datetime,
    day_end: datetime,
    source_codes: list,
    top_n: int | None,
    dry_run: bool,
    checkpoint_key: str | None,
    delay_seconds: float = 0.5,
) -> dict:
    """
    Worker half of the backfill dispatcher: fetch + save + (unless dry_run)
    annotate one day window across a small chunk of sources — the same on-prem
    NLP annotation pass the live annotate stage uses (importance included).

    Relies on the heavy-backfill queue's default ~10min time limit (no per-call
    job_timeout override) plus an internal wall-clock deadline
    (BACKFILL_CHUNK_DEADLINE_SECONDS, threaded into HistoricalBackfillService)
    so it exits cleanly with partial results instead of only relying on
    Celery's hard kill. See services/data/historical.py's module docstring for
    fetch/save/dedup details and the trade-offs this chunking makes.

    Checkpointing is per source-day and outcome-gated: only sources whose fetch
    ran to a real answer ('fetched'/'empty' — see DayResult.outcomes) are marked
    done, so blocklisted/errored/deadline source-days remain resumable.

    Returns {'day': ISO date str, 'sources': [...], 'fetched', 'saved',
    'processed', 'annotated' (whether annotation ran, vs. deferred), 'outcomes':
    {source_code: outcome}}.
    """
    import core.models as m
    from services.cache import redis_set_add
    from services.data.historical import HistoricalBackfillService

    deadline = datetime.now(dt_timezone.utc) + timedelta(seconds=BACKFILL_CHUNK_DEADLINE_SECONDS)

    sources = list(m.Source.objects.filter(code__in=source_codes))
    service = HistoricalBackfillService(sources=sources, top_n=top_n, delay_seconds=delay_seconds)
    result = service.fetch_and_save_day(day_start, day_end, dry_run=dry_run, deadline=deadline)

    processed = 0
    # Backfill annotation switch OFF: fetch/save only — leave the saved
    # articles for a later dedicated annotate + aggregate pass. Read from
    # RuntimeConfig at execution time (dashboard-editable), so flipping it
    # applies to this already-dispatched, in-flight backfill on the next chunk.
    from services.runtime_config import is_backfill_llm_enabled
    llm_enabled = is_backfill_llm_enabled()
    if not dry_run and not llm_enabled and result.saved_ids:
        # Flag them so the live annotate stage skips them too (they'd
        # otherwise annotate these on the next tick, since their created_on is
        # recent). reprocess_corpus_task (scope=deferred) picks them up on demand.
        m.Article.objects.filter(id__in=result.saved_ids).update(annotation_deferred=True)
        logger.info(
            '[backfill] backfill annotation switch OFF — saved %d article(s) for day=%s '
            'with annotation deferred; run reprocess_corpus_task (scope=deferred) later',
            len(result.saved_ids), day_start.date(),
        )
    if not dry_run and llm_enabled and result.saved_ids:
        # One on-prem pass covers classification, geo, sentiment AND importance
        # (the old separate score step is merged into annotate).
        processed = annotate_articles(ids=result.saved_ids)

    if checkpoint_key and not dry_run:
        day_iso = day_start.date().isoformat()
        for code, outcome in result.outcomes.items():
            if outcome not in _CHECKPOINTABLE_OUTCOMES:
                continue
            try:
                redis_set_add(checkpoint_key, f'{day_iso}:{code}', ttl=BACKFILL_CHECKPOINT_TTL_SECONDS)
            except Exception:
                logger.exception('[backfill] failed to mark checkpoint %s/%s:%s', checkpoint_key, day_iso, code)

    return {
        'day': day_start.date().isoformat(), 'sources': source_codes,
        'fetched': result.fetched, 'saved': result.saved,
        'processed': processed,
        'annotated': llm_enabled,
        'outcomes': result.outcomes,
    }


def _dispatch_batches(ids: list, batch_size: int, task, queue: str, **task_kwargs) -> int:
    """Enqueue *task* on *queue* once per batch_size-sized slice of ids. Extra
    keyword args are forwarded to each task invocation. Returns the number of
    batches dispatched — the shared shape behind every per-batch dispatcher in
    this module (annotate_deferred, healing)."""
    from services.queue import enqueue
    batches = 0
    for i in range(0, len(ids), batch_size):
        enqueue(task, ids[i:i + batch_size], queue=queue, **task_kwargs)
        batches += 1
    return batches


@shared_task(**_RETRY_KW)
def annotate_deferred_batch_task(ids: list, rehydrate: bool = False) -> dict:
    """Worker half of reprocess_corpus_task's annotate pass: optionally rehydrate
    the batch's bodies through the current extractor (``rehydrate=True``), then
    run the on-prem annotate pass (services.processing.annotator, same as the
    live annotate stage) over one batch, then clear annotation_deferred. Runs
    on the heavy-backfill queue — isolated from heavy-live so this can't delay
    live annotate/analyze traffic, even though it loads the same model stack.

    Self-healing: any id already at a terminal stage (annotated/refined) and
    already stamped with the current settings.ANNOTATOR_VERSION is skipped
    without touching NLPAnnotator — it's genuinely already correct under
    current classification logic. This makes reprocess_corpus_task safe to
    re-run or double-dispatch freely: overlapping scopes (e.g. 'everything'
    and 'unfinished' back-to-back) become cheap no-ops on the overlap instead
    of a redundant annotate pass.

    Clears the flag for the whole batch — including any article whose
    annotation failed (it retries via the live annotate stage) — so re-runs of
    the dispatcher make forward progress. Returns {'skipped': int, 'processed': int}.
    """
    import core.models as m
    from django.conf import settings
    from services.workflow.articles import _article_uuids, rehydrate_articles

    ids = _article_uuids(ids)
    current_ids = set(m.Article.all_objects.filter(
        id__in=ids,
        stage__in=[m.Article.STAGE_ANNOTATED, m.Article.STAGE_REFINED],
        annotator_version=settings.ANNOTATOR_VERSION,
    ).values_list('id', flat=True))
    todo_ids = [i for i in ids if i not in current_ids]

    if rehydrate and todo_ids:
        rehydrate_articles(todo_ids)
    processed = annotate_articles(ids=todo_ids) if todo_ids else 0
    m.Article.objects.filter(id__in=ids).update(annotation_deferred=False)

    result = {'skipped': len(current_ids), 'processed': processed}
    logger.info('[annotate_deferred_batch] skipped %d already-current, processed %d', result['skipped'], processed)
    return result


@shared_task(**_RETRY_KW)
def heal_refine_batch_task(ids: list) -> int:
    """Worker half of reprocess_corpus_task's refine repair (scope='unfinished'):
    run the configured refine judge (services.processing.refiner, same as the
    live refine stage) over one batch of still-'refine'-stage articles. Runs on
    the heavy-refine queue."""
    from services.workflow.articles import refine_articles
    return refine_articles(ids=ids)


REPROCESS_SCOPES = ('deferred', 'unfinished', 'everything')


@shared_task(**_RETRY_KW)
def reprocess_corpus_task(
    scope: str = 'deferred', start_date=None, end_date=None,
    week_days: int = 7, batch_size: int = 50, limit: int | None = None,
    source_code=None, rehydrate: bool = False,
) -> dict:
    """The one dispatcher behind the dashboard's "Re-process articles" card:
    walk a range week by week (default: the whole corpus, earliest article →
    now) and re-dispatch the on-prem annotate pass to the heavy-backfill queue
    for the articles named by ``scope``. The three scopes are the same operation over a
    different row set, so they share one task:

      * ``'deferred'``   — never-annotated backfill only (annotation_deferred=True,
                           processed_on unset). The step after a fetch-only
                           backfill; pair with ``limit`` to cap a run.
      * ``'unfinished'`` — anything still short of a terminal stage: ``fetched``
                           rows go to annotate, ``refine`` rows to the refine
                           judge, and each week is re-aggregated. Corpus repair.
      * ``'everything'`` — every article, already-``annotated``/``refined`` rows
                           included. Rolls a classifier/taxonomy change across
                           the corpus. (Soft-deleted junk stays hidden — selects
                           through the default manager.)

    Common to every scope: optional ``[start_date, end_date)`` range (pass both
    or neither, filtered on ``published_on``), optional ``source_code`` filter,
    ``rehydrate`` (re-fetch each body through the current extractor before
    annotating — adds live HTTP), and an optional global ``limit`` on articles
    dispatched for annotation. Orchestrator-only (bulk queue); annotate work
    runs on heavy-backfill (reusing annotate_deferred_batch_task, whose
    annotation_deferred clear is a harmless no-op on already-processed rows),
    refine work on heavy-refine (heal_refine_batch_task), and re-aggregation
    on heavy-embed.

    Idempotent — annotate/refine/aggregate are all safe to redo, so re-run any
    window or the whole range freely. Best-effort ordering only (bulk can't
    await the heavy-* queues): a week's aggregate can dispatch before its
    annotate/refine batches finish, and a row promoted mid-run isn't
    reconsidered this pass — both harmless, re-run if a pass doesn't fully settle.

        python manage.py run_task reprocess_corpus_task scope=deferred limit=2000 --sync
        python manage.py run_task reprocess_corpus_task scope=unfinished --sync
        python manage.py run_task reprocess_corpus_task scope=everything \\
            start_date=2023-01-01 end_date=2023-02-01 source_code=bbc-world rehydrate=true --sync

    Returns {'scope', 'weeks', 'annotate_batches', 'refine_batches',
    'aggregate_windows', 'articles_annotated'}.
    """
    import core.models as m
    from services.queue import enqueue

    if scope not in REPROCESS_SCOPES:
        raise ValueError(f'reprocess_corpus_task: unknown scope {scope!r} (expected one of {list(REPROCESS_SCOPES)})')
    if (start_date is None) != (end_date is None):
        raise ValueError('reprocess_corpus_task: start_date and end_date must be given together')

    empty = {'scope': scope, 'weeks': 0, 'annotate_batches': 0, 'refine_batches': 0, 'aggregate_windows': 0, 'articles_annotated': 0}
    if start_date is None:
        earliest = m.Article.objects.order_by('published_on').values_list('published_on', flat=True).first()
        if earliest is None:
            return empty
        start_date = earliest
    else:
        start_date = _parse_backfill_date(start_date)
    end_date = _parse_backfill_date(end_date) if end_date is not None else datetime.now(dt_timezone.utc)

    source_filter = {'source_code': source_code} if source_code else {}
    # Which rows this scope sends to *annotation* each week. 'unfinished' also
    # sends its refine-stage rows to the judge and re-aggregates (handled below).
    annotate_predicate = {
        'deferred': {'annotation_deferred': True, 'processed_on__isnull': True},
        'unfinished': {'stage': m.Article.STAGE_FETCHED},
        'everything': {},
    }[scope]

    step = timedelta(days=week_days)
    weeks = annotate_batches = refine_batches = aggregate_windows = annotated = 0
    remaining = limit
    w_start = start_date
    while w_start < end_date:
        w_end = min(w_start + step, end_date)
        weeks += 1
        window = {'published_on__gte': w_start, 'published_on__lt': w_end, **source_filter}

        annotate_ids = list(m.Article.objects.filter(**window, **annotate_predicate).values_list('id', flat=True))
        if remaining is not None:
            annotate_ids = annotate_ids[:remaining]
            remaining -= len(annotate_ids)
        annotate_batches += _dispatch_batches(
            annotate_ids, batch_size, annotate_deferred_batch_task, queue='heavy-backfill', rehydrate=rehydrate,
        )
        annotated += len(annotate_ids)

        if scope == 'unfinished':
            refine_ids = list(m.Article.objects.filter(**window, stage=m.Article.STAGE_REFINE).values_list('id', flat=True))
            refine_batches += _dispatch_batches(refine_ids, batch_size, heal_refine_batch_task, queue='heavy-refine')
            if not annotate_ids and not refine_ids:
                # Nothing fresh dispatched this week, so annotate_articles/
                # refine_articles won't fire their own debounced aggregate
                # trigger (services.workflow.events.trigger_aggregate_for_articles)
                # for it. Dispatch directly — covers a week whose articles are
                # already terminal but were never aggregated (e.g. a prior
                # interrupted run). When there IS fresh work, the trigger
                # already covers this window; dispatching again here would
                # just re-cluster it twice back to back for no reason.
                enqueue(aggregate_history_window_task, w_start, w_end, True, queue='heavy-embed')
            aggregate_windows += 1

        if remaining is not None and remaining <= 0:
            break
        w_start = w_end

    result = {'scope': scope, 'weeks': weeks, 'annotate_batches': annotate_batches, 'refine_batches': refine_batches, 'aggregate_windows': aggregate_windows, 'articles_annotated': annotated}
    logger.info('reprocess_corpus_task: %s -> %s scope=%s src=%s rehydrate=%s: %s', start_date.date(), end_date.date(), scope, source_code, rehydrate, result)
    return result


@shared_task(**_RETRY_KW)
def resume_deferred_backfill_task() -> dict:
    """Auto-resume watchdog for a large ``scope='deferred'`` backfill: if any
    articles are still ``annotation_deferred=True`` (unprocessed) and no
    ``reprocess_corpus_task`` run is currently queued/running, re-dispatch one
    with ``rehydrate=True``. Gated by ``AUTO_RESUME_DEFERRED_BACKFILL`` (off by
    default) — meant to be scheduled (api/crontab) only while a large deferred
    backfill is in flight, so an interrupted run (worker/broker crash, power
    cut) finishes unattended instead of silently stalling until someone
    notices the deferred count stopped shrinking and manually re-clicks
    "Re-process articles". Redis persistence (docker-compose redis --appendonly)
    already recovers most in-flight Celery state across a restart; this covers
    the remaining edge case where the crash landed in the narrow window before
    a week's work made it into the broker at all, so nothing was left to
    redeliver. A no-op (skips dispatch) whenever a reprocess_corpus_task run is
    already queued/running, so this can't pile up overlapping full-corpus
    scans on top of one that's simply still working through 100k+ articles.
    """
    import core.models as m
    from services.queue import enqueue_bulk

    remaining = m.Article.objects.filter(annotation_deferred=True, processed_on__isnull=True).count()
    if remaining == 0:
        return {'remaining': 0, 'dispatched': False}

    already_in_flight = m.TaskRun.objects.filter(
        task_name=getattr(reprocess_corpus_task, 'name', None) or reprocess_corpus_task.__name__,
        status__in=[m.TaskRun.Status.QUEUED, m.TaskRun.Status.RUNNING],
    ).exists()
    if already_in_flight:
        return {'remaining': remaining, 'dispatched': False, 'reason': 'already in flight'}

    enqueue_bulk(reprocess_corpus_task, scope='deferred', rehydrate=True)
    logger.info('resume_deferred_backfill_task: re-dispatched reprocess_corpus_task(scope=deferred) — %d article(s) remaining', remaining)
    return {'remaining': remaining, 'dispatched': True}


PRIORITY_BACKFILL_BATCH_TAG = 'fc_train_2026_07'  # keep in sync with migrations/core/0026
PRIORITY_BACKFILL_TRAIN_WINDOW_DAYS = 540 + 60     # FORECAST_TRAIN_WINDOW_DAYS + buffer
# Bounds heavy-backfill's single-concurrency job duration — not tied to
# services/stages.py's annotate chunk_size.
PRIORITY_BACKFILL_DISPATCH_BATCH_SIZE = 8


@shared_task(**_RETRY_KW)
def advance_priority_backfill_task() -> dict:
    """Auto-advance watchdog for the July 2026 forecasting-training priority
    backfill: migrations/core/0025-0026 tag a 10k-article cohort
    (Article.priority_backfill_batch=PRIORITY_BACKFILL_BATCH_TAG) and dispatch
    its annotate pass; this task takes it the rest of the way — refine-healing,
    then the aggregate sweep — unattended, once each phase is actually ready.

    Unlike reprocess_corpus_task(scope='unfinished'), which dispatches the same
    three operations but selects by date range and only best-effort-orders them,
    this task targets just this cohort (by BATCH_TAG) and is strictly sequential:
    it won't touch refine until annotate's fetched-count is 0, and won't aggregate
    until refine's is 0 too — aggregate must not cluster the cohort on incomplete
    category/geo/intensity values.

    State machine per tick, one branch fires (checked in pipeline order):
      1. Cohort not tagged yet (0026 hasn't been deployed/applied) -> no-op.
      2. Some of the cohort still at stage='fetched' -> annotate hasn't
         finished; if nothing's currently in flight (a batch could've been
         lost to a worker/broker crash), re-dispatch the remainder. Otherwise
         wait for the next tick.
      3. Annotate is done but some of the cohort is at stage='refine' ->
         dispatch the refine judge over whatever's left, same in-flight guard.
      4. Both empty -> the cohort is fully terminal (annotated/refined).
         Sweep its ~600-day window into Events via the same per-week
         historical aggregator reprocess_corpus_task(scope='unfinished') uses
         internally — routine aggregate/aggregate_full_task only sweep a
         trailing 72h/168h window, so these older backfill articles would
         never otherwise be picked up. Cache-gated (services.cache) so this
         doesn't re-enqueue ~86 aggregate jobs on every tick once it's already
         been done once — aggregate_history_window_task is idempotent/cheap
         to redo, but there's no reason to spam it forever.

    Gated by PRIORITY_BACKFILL_AUTO_ADVANCE (default True — see settings/base.py
    for why this one defaults on unlike AUTO_RESUME_DEFERRED_BACKFILL above).
    Scheduled every 15 min (api/crontab); every branch no-ops cheaply once the
    cohort is fully done, so it's safe to leave scheduled indefinitely.
    """
    import core.models as m
    from services.cache import cache_get, cache_set

    qs = m.Article.objects.filter(priority_backfill_batch=PRIORITY_BACKFILL_BATCH_TAG)
    if not qs.exists():
        return {'stage': 'not-started'}

    def _in_flight(task) -> bool:
        name = getattr(task, 'name', None) or task.__name__
        return m.TaskRun.objects.filter(
            task_name=name, status__in=[m.TaskRun.Status.QUEUED, m.TaskRun.Status.RUNNING],
        ).exists()

    fetched_ids = list(qs.filter(stage=m.Article.STAGE_FETCHED).values_list('id', flat=True))
    if fetched_ids:
        if _in_flight(annotate_deferred_batch_task):
            return {'stage': 'annotate', 'remaining': len(fetched_ids), 'dispatched': False, 'reason': 'already in flight'}
        _dispatch_batches(
            [str(i) for i in fetched_ids], PRIORITY_BACKFILL_DISPATCH_BATCH_SIZE,
            annotate_deferred_batch_task, queue='heavy-backfill', rehydrate=False,
        )
        logger.info('advance_priority_backfill_task: re-dispatched annotate for %d article(s)', len(fetched_ids))
        return {'stage': 'annotate', 'remaining': len(fetched_ids), 'dispatched': True}

    refine_ids = list(qs.filter(stage=m.Article.STAGE_REFINE).values_list('id', flat=True))
    if refine_ids:
        if _in_flight(heal_refine_batch_task):
            return {'stage': 'refine', 'remaining': len(refine_ids), 'dispatched': False, 'reason': 'already in flight'}
        _dispatch_batches(
            [str(i) for i in refine_ids], PRIORITY_BACKFILL_DISPATCH_BATCH_SIZE,
            heal_refine_batch_task, queue='heavy-refine',
        )
        logger.info('advance_priority_backfill_task: dispatched refine for %d article(s)', len(refine_ids))
        return {'stage': 'refine', 'remaining': len(refine_ids), 'dispatched': True}

    marker = f'priority_backfill:{PRIORITY_BACKFILL_BATCH_TAG}:aggregated'
    if cache_get(marker):
        return {'stage': 'done'}

    from services.queue import enqueue

    now = datetime.now(dt_timezone.utc)
    w_start = now - timedelta(days=PRIORITY_BACKFILL_TRAIN_WINDOW_DAYS)
    step = timedelta(days=7)
    weeks = 0
    while w_start < now:
        w_end = min(w_start + step, now)
        enqueue(aggregate_history_window_task, w_start, w_end, True, queue='heavy-embed')
        weeks += 1
        w_start = w_end
    cache_set(marker, True, timeout=None)
    logger.info('advance_priority_backfill_task: cohort fully terminal — dispatched %d aggregate window(s)', weeks)
    return {'stage': 'aggregate', 'weeks_dispatched': weeks}


def _parse_backfill_date(value) -> datetime:
    """Normalize a backfill bound to a UTC datetime (accepts YYYY-MM-DD strings)."""
    if isinstance(value, datetime):
        return value
    d = datetime.strptime(value, '%Y-%m-%d')
    return d.replace(tzinfo=dt_timezone.utc)


# ── Forecasting tasks (event-fused symbol prediction) ────────────────────────────

@shared_task(**_RETRY_KW)
def backfill_prices_task(
    symbols: list[str] | None = None, years: int = 10, full: bool = False,
) -> int:
    """Backfill daily OHLC PriceBar history for the indicator panel.

    Incremental by default (only the tail since the last stored bar is fetched), so
    the weekly scheduled run is cheap; the first run on an empty table pulls the full
    ``years`` window. ``full=True`` forces a complete re-pull.
    """
    from services.forecasting.history import backfill_all
    results = backfill_all(symbols=symbols, years=years, full=full)
    return sum(results.values())


@shared_task(**_RETRY_KW)
def train_forecast_model_task(symbols: list[str] | None = None) -> int:
    """Train a SymbolForecastModel for every (panel symbol, horizon) pair —
    one model per symbol, each with its own tuned hyperparameters (see
    services/forecasting/model.py's module docstring for why). Pass
    ``symbols`` to retrain only a subset instead of the whole panel.

    Uses the evidence-gated events arm (``use_gate=True``, ``router='rules'``)
    rather than applying event features uniformly — see ``gating.py``'s module
    docstring: events only demonstrably help 1 of 8 panel pairs (GC=F h1), so
    every other pair is served price-only rather than an unvalidated events lift."""
    from django.conf import settings
    if not settings.FORECAST_ENABLED:
        return 0
    from services.forecasting.routing import get_panel_symbols
    from services.forecasting.training import train_panel

    result = train_panel(symbols or list(get_panel_symbols()), list(settings.FORECAST_HORIZONS_DAYS),
                          router='rules', use_gate=True)
    return result['trained']


@shared_task
def run_forecast_task() -> int:
    """Write one Forecast row per (panel symbol, horizon) from the latest models.

    Per-pair min_event_weight overrides (``gating.get_min_event_weight`` — currently
    just GC=F 1d, see services/forecasting/training.py) are applied here too, not just
    at training time: predicting with the global default weight for a pair trained on
    a stricter, filtered event set would mean the served features don't match the
    distribution the model was actually fit on for that pair."""
    from django.conf import settings
    if not settings.FORECAST_ENABLED:
        return 0
    from services.forecasting import features, rationale as rationale_svc
    from services.forecasting.gating import get_min_event_weight
    from services.forecasting.model import SymbolForecastModel
    from services.market_symbols import get_symbol_meta
    from core import models as core_models

    fm = features.build_feature_matrix(include_events=True, min_event_weight=settings.FORECAST_MIN_EVENT_WEIGHT)
    if fm.empty:
        return 0
    symbol_meta = get_symbol_meta()
    now = datetime.now(dt_timezone.utc)
    router = settings.FORECAST_ROUTER
    rows = []
    # Rationale is per symbol, not per horizon — the driving events don't
    # depend on horizon, so generate it once per symbol and reuse across both.
    rationale_by_symbol: dict[str, str] = {}
    override_fms = {}
    for h in settings.FORECAST_HORIZONS_DAYS:
        preds = []
        for symbol, group in fm.groupby('symbol'):
            override_w = get_min_event_weight(symbol, h)
            if override_w is not None:
                if override_w not in override_fms:
                    override_fms[override_w] = features.build_feature_matrix(
                        include_events=True, min_event_weight=override_w,
                    )
                fm_override = override_fms[override_w]
                if not fm_override.empty:
                    matched = fm_override[fm_override['symbol'] == symbol]
                    if not matched.empty:
                        group = matched
            model = SymbolForecastModel.load(symbol, h)
            if model is not None:
                preds.extend(model.predict_rows(group))
        for p in preds:
            symbol = p['symbol']
            stream_key = symbol_meta.get(symbol, ('', ''))[0]
            if symbol not in rationale_by_symbol:
                top_events = rationale_svc.top_events_for_symbol(symbol, p['as_of_date'])
                rationale_by_symbol[symbol] = rationale_svc.generate_rationale(
                    symbol, p['direction'], p['predicted_change_pct'], top_events,
                )
            rows.append(core_models.Forecast(
                symbol=symbol, stream_key=stream_key, generated_at=now,
                as_of_date=p['as_of_date'], horizon_days=h, direction=p['direction'],
                proba_up=p['proba_up'], predicted_change_pct=p['predicted_change_pct'],
                predicted_price=p['predicted_price'], band_low=p['band_low'],
                band_high=p['band_high'], confidence=p['confidence'],
                validated_signal=p['validated_signal'],
                predicted_volatility_pct=p['predicted_volatility_pct'],
                volatility_signal_validated=p['volatility_signal_validated'],
                current_value=p['current_value'], router_source=router,
                model_version=p['model_version'], rationale=rationale_by_symbol[symbol],
            ))
    if rows:
        core_models.Forecast.objects.bulk_create(rows)
    return len(rows)


# ── Article maintenance ───────────────────────────────────────────────────────
# (Importance scoring runs inside the 'annotate' stage — see services/stages.py.)
# Article deletion is intentionally not implemented: every record is kept as
# training/distillation data. There are no cleanup/prune tasks.

@shared_task
def adjust_source_weights_task() -> int:
    """
    Nudge Source.weight based on 30-day event yield rate.
    Sources whose articles consistently land in Events drift up; noisy sources drift down.
    weight_locked=True sources are skipped. The adjusted weight feeds the
    annotate stage's importance scoring (services/scoring/ImportanceScorer).
    """
    from core import models as core_models

    cutoff  = datetime.now(dt_timezone.utc) - timedelta(days=30)
    sources = list(core_models.Source.objects.filter(is_enabled=True))
    if not sources:
        return 0

    # Load all article IDs referenced by recent events once — avoid per-source DB
    # round-trips. .iterator() streams the scan so the full queryset result cache
    # isn't held alongside the set being built (the window is 30d-bounded, so the
    # set itself stays modest).
    all_event_article_ids: set[str] = {
        str(aid)
        for article_ids in core_models.Event.objects.filter(started_at__gte=cutoff)
        .values_list('article_ids', flat=True)
        .iterator(chunk_size=5000)
        for aid in (article_ids or [])
    }

    # Same rationale as the event-article-id set above: one query for every
    # enabled source's recent articles, grouped in Python, instead of one per source.
    enabled_codes = [s.code for s in sources if not s.weight_locked]
    articles_by_source: dict[str, list] = {code: [] for code in enabled_codes}
    for source_code, article_id in (
        core_models.Article.objects.filter(source_code__in=enabled_codes, created_on__gte=cutoff)
        .values_list('source_code', 'id')
        .iterator(chunk_size=5000)
    ):
        articles_by_source[source_code].append(article_id)

    adjusted = 0
    for source in sources:
        if source.weight_locked:
            continue

        source_article_ids = articles_by_source[source.code]
        total = len(source_article_ids)
        if total < 10:
            continue

        event_count = sum(1 for aid in source_article_ids if str(aid) in all_event_article_ids)
        yield_rate  = event_count / total

        if yield_rate >= 0.3:
            new_weight = min(round(source.weight + 0.1, 2), 2.0)
        elif yield_rate < 0.1:
            new_weight = max(round(source.weight - 0.1, 2), 0.5)
        else:
            continue

        if abs(new_weight - source.weight) > 0.001:
            source.weight = new_weight
            source.save(update_fields=['weight'])
            logger.info('[weights] %s: yield=%.0f%% → weight %.2f', source.code, yield_rate * 100, new_weight)
            adjusted += 1

    return adjusted


@shared_task
def prune_task_runs_task() -> int:
    """Delete TaskRun rows older than settings.TASK_RUN_RETENTION_DAYS.

    TaskRun (services/queue.py) is written on every pipeline tick, stage chunk,
    and stream run with no natural cap, unlike Article (kept forever as
    training data) — a TaskRun row has no value once it's aged out of the
    admin dashboard's history window, so unlike article deletion this is
    intentionally implemented to keep the collection (and its indexes) from
    growing unbounded in Mongo.
    """
    from django.conf import settings
    from core import models as core_models

    cutoff = datetime.now(dt_timezone.utc) - timedelta(days=settings.TASK_RUN_RETENTION_DAYS)
    deleted, _ = core_models.TaskRun.objects.filter(started_at__lt=cutoff).delete()
    if deleted:
        logger.info('[maintenance] pruned %d TaskRun row(s) older than %dd', deleted, settings.TASK_RUN_RETENTION_DAYS)
    return deleted


@shared_task
def score_forecasts_task() -> int:
    """Fill realized outcomes for forecasts whose horizon has elapsed."""
    from core import models as core_models

    pending = list(core_models.Forecast.objects.filter(realized_direction__isnull=True))
    if not pending:
        return 0

    now = datetime.now(dt_timezone.utc)

    # Batch PriceBar lookups by symbol to avoid one query per forecast.
    earliest_by_symbol: dict[str, datetime] = {}
    for f in pending:
        if f.current_value is None or f.current_value == 0:
            continue
        prev = earliest_by_symbol.get(f.symbol)
        if prev is None or f.as_of_date < prev:
            earliest_by_symbol[f.symbol] = f.as_of_date

    # {symbol: [(date, close), ...]} sorted ascending — one query per symbol.
    bars_by_symbol: dict[str, list[tuple]] = {}
    for symbol, earliest in earliest_by_symbol.items():
        bars_by_symbol[symbol] = list(
            core_models.PriceBar.objects.filter(
                symbol=symbol, interval='1d', date__gt=earliest,
            ).order_by('date').values_list('date', 'close')
        )

    to_save = []
    for f in pending:
        if f.current_value is None or f.current_value == 0:
            continue
        bars = bars_by_symbol.get(f.symbol, [])
        future = [close for date, close in bars if date > f.as_of_date][:f.horizon_days]
        if len(future) < f.horizon_days:
            continue  # horizon not elapsed yet
        ret = future[-1] / f.current_value - 1
        f.realized_change_pct = round(ret * 100, 4)
        f.realized_direction = 'up' if ret > 0 else 'down'
        pred_up = f.proba_up > 0.5
        f.is_correct = (pred_up and ret > 0) or (not pred_up and ret <= 0)
        f.scored_at = now
        to_save.append(f)

    if to_save:
        core_models.Forecast.objects.bulk_update(
            to_save, ['realized_change_pct', 'realized_direction', 'is_correct', 'scored_at'],
        )
    return len(to_save)
