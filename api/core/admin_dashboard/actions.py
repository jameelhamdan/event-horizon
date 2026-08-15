"""POST action handlers for the admin operations dashboard.

Every mutation the dashboard can trigger lives here: one-click crontab-task
buttons, stage dispatch, backfill/reprocess forms, stream runs, and job
cancellation. Each ``_handle_*`` takes the request, enqueues work, sets a
message, and redirects — none of them render.

Read-only page data lives in ``panels.py``; the two never call each other.
"""

import logging

from django.contrib import messages
from django.shortcuts import redirect

logger = logging.getLogger(__name__)


_TASK_ACTIONS = {
    'refresh_topics': ('refresh_topics_task', 'Topic refresh enqueued (Wikipedia current events + LLM enrichment).'),
    'discover_topics': ('discover_topics_task', 'Topic discovery enqueued (LLM over recent events).'),
    'generate_newsletter': ('generate_newsletter_task', 'Newsletter generation enqueued — WILL EMAIL SUBSCRIBERS when it completes.'),
    'pipeline_health': ('pipeline_health_task', 'Health report enqueued — the Health section refreshes on next page load.'),
    'adjust_source_weights': ('adjust_source_weights_task', 'Source-weight adjustment enqueued.'),
    'score_forecasts': ('score_forecasts_task', 'Forecast scoring enqueued.'),
    'refresh_openrouter_models': ('refresh_openrouter_models_task', 'OpenRouter model refresh enqueued.'),
}

_STREAM_NAMES = ('prices', 'earthquakes', 'forex')


def handle_action(request):
    from services.queue import enqueue, enqueue_bulk
    from services import tasks as T
    from services.task_registry import queue_for_task, resolve_task

    action = request.POST.get('dashboard_action', '')
    try:
        if action in _TASK_ACTIONS:
            task_name, msg = _TASK_ACTIONS[action]
            func = resolve_task(task_name)
            if func is None:
                raise ValueError(f'Unknown task {task_name!r}')
            enqueue(func, queue=queue_for_task(task_name))
            _ok(request, msg)
        elif action == 'run_stream':
            _handle_run_stream(request)
        elif action == 'aggregate_history':
            _handle_aggregate_history(request)
        elif action == 'retroactive_tag_topic':
            _handle_retroactive_tag(request)
        elif action == 'run_pipeline':
            # force=True: dispatch every enabled stage with pending work,
            # skipping the per-stage cadence gates (see services/stages.py).
            enqueue(T.pipeline_tick_task, True, queue='default')
            _ok(request, 'Pipeline tick enqueued (all due stages, cadence gates skipped).')
        elif action == 'backfill_prices':
            enqueue_bulk(T.backfill_prices_task, years=10)
            _ok(request, 'Price backfill enqueued (10y, all active symbols).')
        elif action == 'backfill_articles_until':
            _handle_backfill_until(request)
        elif action == 'reprocess_corpus':
            _handle_reprocess_corpus(request)
        elif action == 'retrain_forecast':
            enqueue_bulk(T.train_forecast_model_task)
            enqueue_bulk(T.run_forecast_task)
            _ok(request, 'Forecast retrain + run enqueued (bulk queue).')
        elif action == 'rerun_bootstrap':
            enqueue(T.bootstrap_initial_data_task, True, queue='default', job_timeout=-1)
            _ok(request, 'First-load bootstrap re-triggered (force).')
        elif action == 'reprocess':
            _handle_reprocess(request)
        elif action == 'set_llm_flag':
            _handle_set_llm_flag(request)
        elif action == 'cancel_job':
            _handle_cancel(request)
        else:
            messages.error(request, f'Unknown action: {action}')
    except Exception as exc:  # noqa: BLE001
        logger.exception('[dashboard] action %s failed', action)
        messages.error(request, f'Action failed: {exc}')
    return redirect(request.path)


def _handle_reprocess(request):
    """Re-dispatch one pipeline stage. The posted value is a stage name from
    services/stages.py — the button, the count next to it, and the dispatch all
    read the same registry entry, so they can't disagree."""
    from services.queue import enqueue
    from services.stages import REGISTRY
    from services import tasks as T

    stage = request.POST.get('stage', '')
    if stage not in REGISTRY:
        messages.error(request, f'Unknown reprocess stage: {stage}')
        return
    enqueue(T.dispatch_stage_task, stage, queue='default')
    _ok(request, f'Stage "{stage}" dispatch enqueued.')


def _handle_set_llm_flag(request):
    """Flip a live LLM master switch (RuntimeConfig) — 'live' or 'backfill'.

    Takes effect on the next tick / next backfill chunk (services stages and
    backfill_day_chunk_task read RuntimeConfig at execution time), including an
    already-dispatched, in-flight backfill — no restart."""
    from services.runtime_config import set_llm_flag

    flag = request.POST.get('flag', '')
    enabled = request.POST.get('enabled', '').lower() == 'true'
    try:
        label = set_llm_flag(flag, enabled)
    except ValueError as exc:
        messages.error(request, str(exc))
        return
    _ok(request, f'{label} LLM {"enabled" if enabled else "disabled"}.')


def _parse_date_range(request, required: bool):
    """Parse the POST ``start_date``/``end_date`` fields (YYYY-MM-DD) into UTC
    datetimes — the one date-range convention shared by every "Backfill &
    history" action (fetch/annotate/aggregate all take the same two fields).

    ``required=True``: both must be present. ``required=False``: both blank
    means "no filter" — returns ``(None, None)``; exactly one filled is an
    error (give both or neither).

    Returns ``(start, end)`` on success. On invalid input, records a
    ``messages.error`` and returns ``None`` — the caller should check for that
    and return without proceeding.
    """
    from datetime import date, datetime, timezone as dt_timezone

    raws = {f: request.POST.get(f, '').strip() for f in ('start_date', 'end_date')}
    if not required and not any(raws.values()):
        return None, None
    if not required and not all(raws.values()):
        messages.error(request, 'Give both start_date and end_date, or leave both blank.')
        return None

    parsed = {}
    for field, raw in raws.items():
        try:
            d = date.fromisoformat(raw)
        except ValueError:
            messages.error(request, f'Invalid {field} {raw!r} — expected YYYY-MM-DD.')
            return None
        parsed[field] = datetime(d.year, d.month, d.day, tzinfo=dt_timezone.utc)
    if parsed['start_date'] >= parsed['end_date']:
        messages.error(request, 'start_date must be before end_date.')
        return None
    return parsed['start_date'], parsed['end_date']


def _period_phrase(start_date, end_date, if_blank: str) -> str:
    """' for <start> → <end>' if a range was given, else ``if_blank`` — the
    shared phrasing for action messages whose range is optional (annotate
    deferred, healing)."""
    if start_date is None:
        return if_blank
    return f' for {start_date.date()} → {end_date.date()}'


def _handle_backfill_until(request):
    """Backfill articles over an explicit [start_date, end_date) range.

    Mirrors ``manage.py backfill_history``. ``source_code`` is optional —
    blank means all enabled RSS sources. ``annotate_inline`` folds the
    separate "Enable historical-backfill LLM" toggle into this same submit —
    each fetched chunk annotates itself immediately (on fresh, just-fetched
    content — no rehydrate needed) instead of landing in the deferred
    backlog for a later ``Re-process articles`` click. Only ever turns the
    flag ON here; leaving it unticked doesn't turn an already-on flag off,
    since this form isn't the intended off-switch for that shared setting.
    """
    from services.queue import enqueue
    from services import tasks as T

    date_range = _parse_date_range(request, required=True)
    if date_range is None:
        return
    start_date, end_date = date_range
    source_code = request.POST.get('source_code', '').strip()

    if request.POST.get('annotate_inline') in ('1', 'true', 'on'):
        from services.runtime_config import set_llm_flag
        set_llm_flag('backfill', True)

    if source_code:
        import core.models as m
        if not m.Source.objects.filter(code=source_code).exists():
            messages.error(request, f'Source "{source_code}" not found.')
            return
        enqueue(T.backfill_history_task, start_date, end_date, source_code, queue='bulk')
        _ok(request, f'Article backfill enqueued for "{source_code}": {start_date.date()} → {end_date.date()}.')
    else:
        enqueue(T.backfill_history_task, start_date, end_date, None, queue='bulk')
        _ok(request, f'Article backfill enqueued (all sources): {start_date.date()} → {end_date.date()}.')


# Human label per reprocess_corpus_task scope, for the confirmation message.
# The scope set itself lives on the task (tasks.REPROCESS_SCOPES) — single
# source of truth, validated against below.
_REPROCESS_SCOPE_LABELS = {
    'deferred': 'deferred articles',
    'unfinished': 'unfinished articles (+ re-aggregate)',
    'everything': 'every article, already-annotated included',
}


def _handle_reprocess_corpus(request):
    """Dispatch ``reprocess_corpus_task`` over the corpus (or a date range),
    with the ``scope`` field selecting which rows — the single dashboard control
    behind all re-processing (deferred / unfinished / everything). Every scope
    takes the same optional date range (blank = whole corpus) and ``rehydrate``
    toggle (re-fetch each article body through the current extractor first);
    'deferred' also honours an optional ``limit`` — blank means uncapped (the
    whole deferred backlog in one dispatch), matching how 'unfinished'/
    'everything' already behave with no limit field at all; a number is only
    for deliberately capping a test run smaller."""
    from services.queue import enqueue_bulk
    from services import tasks as T

    scope = request.POST.get('scope', 'deferred')
    if scope not in T.REPROCESS_SCOPES:
        messages.error(request, f'Unknown re-process scope: {scope}')
        return
    date_range = _parse_date_range(request, required=False)
    if date_range is None:
        return
    start_date, end_date = date_range
    rehydrate = request.POST.get('rehydrate') in ('1', 'true', 'on')

    kwargs = {'scope': scope, 'start_date': start_date, 'end_date': end_date, 'rehydrate': rehydrate}
    if scope == 'deferred':
        limit = _int_or(request.POST.get('limit'), None)
        if limit is not None:
            kwargs['limit'] = limit
    enqueue_bulk(T.reprocess_corpus_task, **kwargs)

    period = _period_phrase(start_date, end_date, ' across the whole corpus')
    extra = ' + rehydrate' if rehydrate else ''
    _ok(request, f'Re-processing dispatched: annotate {_REPROCESS_SCOPE_LABELS[scope]}{period}{extra} — '
                  'walks onto heavy-backfill/heavy-refine and returns immediately. Watch Article states below; safe to re-run.')


def _handle_run_stream(request):
    """Run one stream collector now (prices/earthquakes/forex). The task
    itself no-ops when the stream's feature flag is off, so this is always safe."""
    from services.queue import enqueue
    from services import tasks as T

    name = request.POST.get('stream', '')
    if name not in _STREAM_NAMES:
        messages.error(request, f'Unknown stream: {name}')
        return
    enqueue(T.run_stream_task, name, queue='default')
    _ok(request, f'Stream "{name}" run enqueued.')


def _handle_aggregate_history(request):
    """Aggregate backfilled articles into Events over a historical date range.

    The missing second half of every article backfill: the live aggregate
    stage only looks back 168h, so backfilled articles never form Events until
    aggregate_history_task walks their date range. Idempotent (upsert keyed on
    location/category/day). Mirrors bootstrap_initial_data_task's usage —
    bulk queue, no time cap.
    """
    from services.queue import enqueue_bulk
    from services import tasks as T

    date_range = _parse_date_range(request, required=True)
    if date_range is None:
        return
    start_date, end_date = date_range
    enqueue_bulk(T.aggregate_history_task, start_date, end_date)
    _ok(request, f'Historical aggregation enqueued for {start_date.date()} → {end_date.date()} (bulk queue).')


def _handle_retroactive_tag(request):
    """Retroactively tag historical events for one topic (slug + lookback)."""
    from services.queue import enqueue
    from services import tasks as T
    import core.models as m

    slug = request.POST.get('topic_slug', '').strip()
    if not slug:
        messages.error(request, 'No topic slug provided.')
        return
    if not m.Topic.objects.filter(slug=slug).exists():
        messages.error(request, f'Topic "{slug}" not found.')
        return
    raw_hours = request.POST.get('lookback_hours', '').strip() or '72'
    try:
        lookback_hours = int(raw_hours)
        if lookback_hours <= 0:
            raise ValueError
    except ValueError:
        messages.error(request, f'Invalid lookback hours {raw_hours!r} — expected a positive integer.')
        return
    enqueue(T.retroactive_tag_topic_task, slug, lookback_hours, queue='default')
    _ok(request, f'Retroactive tagging enqueued for "{slug}" (lookback {lookback_hours}h).')


def _handle_cancel(request):
    job_id = request.POST.get('job_id', '').strip()
    if not job_id:
        messages.error(request, 'No job id provided.')
        return
    from app.celery import app as celery_app
    cancelled = False
    try:
        celery_app.control.revoke(job_id, terminate=True, signal='SIGTERM')
        cancelled = True
    except Exception:  # noqa: BLE001
        pass
    if cancelled:
        _ok(request, f'Cancel requested for job {job_id}.')
    else:
        messages.error(request, f'Could not cancel job {job_id}.')


def _ok(request, msg):
    messages.success(request, msg)


def _int_or(value, default: int | None) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default
