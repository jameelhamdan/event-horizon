"""Read-only data collectors for the admin operations dashboard.

One function per page section, each returning plain data for the template.
Data sources: ``api/crontab`` (upcoming runs), Flower's ``/workers?json=1``
(live worker ground truth — per-task detail lives in the task browser at
``/admin/core/taskrun/``), Flower's ``/api/queues/length`` (per-queue backlog
off the Redis broker), ``pipeline_coverage()`` (per-stage gaps), and forecast
artifacts/rows.

These are called concurrently by ``views.dashboard_view`` — each must be
independently safe to run on its own thread, and must not mutate anything.
Mutations live in ``actions.py``.
"""

import logging
import os
from datetime import datetime, timedelta, timezone

from core.admin_charts import (
    _ANNOTATED_COLOR,
    _ARTICLES_LINE_COLOR,
    _CATEGORY_COLORS,
    _REFINED_COLOR,
    render_events_chart_svg,
    render_processing_chart_svg,
)

logger = logging.getLogger(__name__)


# ── Data gathering ───────────────────────────────────────────────────────────

def upcoming():
    """Next scheduled time per task from api/crontab."""
    try:
        from core.utils.crontab_schedule import upcoming_runs
        return upcoming_runs()
    except Exception as exc:  # noqa: BLE001
        logger.debug('[dashboard] upcoming unavailable: %s', exc)
        return []


def flower_status():
    """Live worker snapshot from Flower's events-based state (ground truth for
    what is actually online/executing, unlike best-effort TaskRun rows).

    ``GET {FLOWER_INTERNAL_URL}/flower/workers?json=1`` returns
    ``{"data": [worker dicts]}`` — event counters keyed 'task-received',
    'task-succeeded', … plus hostname/status/active/processed/loadavg. Counter
    keys contain dashes, so normalize them here (templates can't look them up).
    """
    from django.conf import settings

    try:
        import requests

        resp = requests.get(f'{settings.FLOWER_INTERNAL_URL}/flower/workers', params={'json': 1}, timeout=4)
        resp.raise_for_status()
        data = resp.json().get('data', [])
    except Exception as exc:  # noqa: BLE001
        logger.debug('[dashboard] flower unavailable: %s', exc)
        return {'available': False}

    workers = [
        {
            'hostname': w.get('hostname', '?'),
            'online': bool(w.get('status')),
            'active': w.get('active') or 0,
            'processed': w.get('processed') or 0,
            'succeeded': w.get('task-succeeded', 0),
            'failed': w.get('task-failed', 0),
            'retried': w.get('task-retried', 0),
            'loadavg': w.get('loadavg'),
        }
        for w in data
    ]
    workers.sort(key=lambda w: w['hostname'])
    return {'available': True, 'workers': workers}


# Friendly label for each queue — mirrors the worker-type split documented in
# CLAUDE.md (default = light I/O, the four heavy-* queues split the NLP/LLM
# model stack by footprint, bulk = long one-shot jobs + pure dispatchers).
_QUEUE_LABELS = {
    'default': 'default — light I/O (fetch, stream collectors, stage dispatch, route)',
    'heavy-live': 'heavy-live — live analyze/annotate (full local NLP stack)',
    'heavy-backfill': 'heavy-backfill — backfill/deferred annotate (same stack, isolated from live)',
    'heavy-refine': 'heavy-refine — refine judge (MiniLM + zeroshot ensemble)',
    'heavy-embed': 'heavy-embed — aggregate/tag + embedding-only dispatchers (MiniLM only)',
    'bulk': 'bulk — long jobs + dispatchers (backfills, reprocess, forecast)',
}


def queue_depths():
    """Backlog depth per Celery queue — how many messages are sitting in Redis
    waiting for a worker, as opposed to ``flower_status``'s per-worker
    "active" count (currently executing). This is what actually tells you
    whether e.g. the heavy queue is backed up (single worker, easy to
    saturate — see reprocess_corpus_task's double-dispatch risk).

    ``GET {FLOWER_INTERNAL_URL}/flower/api/queues/length`` returns
    ``{"active_queues": [{"name": "heavy", "messages": 1234}, ...]}`` — Flower
    reads this straight off the Redis broker, so it reflects reality even if
    a worker container is down.
    """
    from django.conf import settings

    try:
        import requests

        resp = requests.get(f'{settings.FLOWER_INTERNAL_URL}/flower/api/queues/length', timeout=4)
        resp.raise_for_status()
        queues = resp.json().get('active_queues', [])
    except Exception as exc:  # noqa: BLE001
        logger.debug('[dashboard] flower queue depth unavailable: %s', exc)
        return {'available': False}

    rows = [
        {'name': q.get('name', '?'), 'label': _QUEUE_LABELS.get(q.get('name'), q.get('name', '?')),
         'messages': q.get('messages') or 0}
        for q in queues
    ]
    rows.sort(key=lambda r: r['name'])
    return {'available': True, 'rows': rows}


# Health report is written every 30 min (crontab) — older than 2× that means
# the health task itself (or the whole cron/queue path) is stuck.
_HEALTH_MAX_AGE_MINUTES = 60


def health_status():
    """Last pipeline_health_task report from Redis, template-ready.

    Returns {'available', 'at', 'report_stale', 'freshness', 'current_topics',
    'stages'} — see services.tasks.pipeline_health_task for the report shape.
    """
    try:
        from services.cache import KEY_PIPELINE_HEALTH_LAST, cache_get
        payload = cache_get(KEY_PIPELINE_HEALTH_LAST)
    except Exception as exc:  # noqa: BLE001
        logger.debug('[dashboard] health unavailable: %s', exc)
        payload = None
    if not payload:
        return {'available': False}

    report = payload.get('report') or {}
    at = None
    try:
        at = datetime.fromisoformat(payload.get('at', ''))
    except (TypeError, ValueError):
        pass
    report_stale = at is None or at < datetime.now(timezone.utc) - timedelta(minutes=_HEALTH_MAX_AGE_MINUTES)

    freshness = [
        {'name': name, 'latest': info.get('latest'), 'ok': info.get('ok', False)}
        for name, info in report.items()
        if isinstance(info, dict) and 'latest' in info
    ]
    stages = [
        {
            'name': name,
            'pending': info.get('pending'),
            'last_dispatch': info.get('last_dispatch'),
            'ok': info.get('ok', False),
        }
        for name, info in (report.get('stages') or {}).items()
    ]
    providers = [
        {
            'name': name,
            'err_total': info.get('err_total'),
            'last_ok': info.get('last_ok'),
            'last_err': info.get('last_err'),
            'ok': info.get('ok', False),
        }
        for name, info in (report.get('providers') or {}).items()
    ]
    return {
        'available': True,
        'at': at,
        'report_stale': report_stale,
        'freshness': freshness,
        'current_topics': report.get('current_topics'),
        'stages': stages,
        'providers': providers,
    }


def forecast_status():
    from django.conf import settings
    from core.models import Forecast

    status = {'enabled': getattr(settings, 'FORECAST_ENABLED', False), 'artifacts': []}
    model_dir = getattr(settings, 'FORECAST_MODEL_DIR', '')
    if model_dir and os.path.isdir(model_dir):
        for fn in sorted(os.listdir(model_dir)):
            if fn.endswith('.joblib'):
                p = os.path.join(model_dir, fn)
                status['artifacts'].append({'name': fn, 'mtime': datetime.fromtimestamp(os.path.getmtime(p), tz=timezone.utc)})
    latest = Forecast.objects.order_by('-generated_at').values_list('generated_at', flat=True).first()
    status['last_forecast'] = latest
    scored = Forecast.objects.filter(is_correct__isnull=False)
    total = scored.count()
    correct = scored.filter(is_correct=True).count()
    status['accuracy'] = round(correct / total, 3) if total else None
    status['scored'] = total
    return status


def llm_status():
    """
    Per-provider call stats (ok/err/avg_ms) + debounce state from Redis.
    Debounce keys: llm:debounce:{provider}:{hash}  — count active ones per provider.
    Stats keys:    llm:req:{provider}:{ok|err|ms|last_ok|last_err}
    """
    try:
        from django.conf import settings
        from services.cache import get_redis_client, key_llm_debounce_scan_pattern, key_llm_req_stat
        rc = get_redis_client(write=False)

        all_providers: set[str] = set()
        for route in settings.LLM_ROUTES.values():
            # A route is a name or a list of legs; a leg is a name or a set of
            # names (balanced group). Flatten one level so groups don't leak an
            # unhashable set into all_providers.
            for leg in ([route] if isinstance(route, str) else route):
                if isinstance(leg, (set, frozenset, list, tuple)):
                    all_providers.update(leg)
                else:
                    all_providers.add(leg)

        rows = []
        for provider in sorted(all_providers):
            ok  = int(rc.get(key_llm_req_stat(provider, 'ok'))  or 0)
            err = int(rc.get(key_llm_req_stat(provider, 'err')) or 0)
            ms  = float(rc.get(key_llm_req_stat(provider, 'ms')) or 0)
            avg_ms = int(ms / (ok + err)) if (ok + err) else 0

            last_ok_ts  = rc.get(key_llm_req_stat(provider, 'last_ok'))
            last_err_ts = rc.get(key_llm_req_stat(provider, 'last_err'))
            last_ok  = datetime.fromtimestamp(int(last_ok_ts),  tz=timezone.utc) if last_ok_ts  else None
            last_err = datetime.fromtimestamp(int(last_err_ts), tz=timezone.utc) if last_err_ts else None

            # Count active debounce tokens and find shortest remaining TTL
            debounce_keys = rc.keys(key_llm_debounce_scan_pattern(provider))
            debounced = 0
            min_ttl: int | None = None
            for k in debounce_keys:
                ttl = rc.ttl(k)
                if ttl > 0:
                    debounced += 1
                    if min_ttl is None or ttl < min_ttl:
                        min_ttl = ttl

            rows.append({
                'provider': provider,
                'ok': ok,
                'err': err,
                'avg_ms': avg_ms,
                'debounced': debounced,
                'cooldown_s': min_ttl,
                'last_ok': last_ok,
                'last_err': last_err,
            })
        return rows
    except Exception as exc:
        logger.debug('[dashboard] llm_status unavailable: %s', exc)
        return []


# Pipeline position for each stage — mirrors the fetch → {analyze | annotate →
# refine} → aggregate → tag → route diagram in CLAUDE.md. analyze/annotate
# share step 2: they're parallel branches over the same 'fetched' input,
# partitioned by article freshness (see services/stages.py), not a sequence.
# Used to number the Stages table and to tie the Actions tab's historical-range
# equivalents (Backfill & history) to the same terminology/order.
_STAGE_STEP = {'fetch': 1, 'analyze': 2, 'annotate': 2, 'refine': 3, 'aggregate': 4, 'tag': 5, 'route': 6}

# 'aggregate' is a singleton stage (no per-record Reprocess button — see
# pipeline_coverage) whose only manual trigger for a historical date range
# lives in the Actions tab instead of here; point there rather than leaving
# the row's action cell silently empty.
_STAGE_NOTE = {'aggregate': 'historical range: see Backfill & history ↓'}


def coverage():
    from services.workflow import pipeline_coverage
    rows = pipeline_coverage()
    for row in rows:
        row['step'] = _STAGE_STEP.get(row['stage'])
        row['note'] = _STAGE_NOTE.get(row['stage'])
    return rows


def article_states():
    """Article census by pipeline stage (the stored Article.stage field — the
    same field the annotate/refine stage predicates filter on, so the numbers
    can't drift from what the stages actually select). Terminal articles are
    split into located / no-location for visibility into location coverage.

    Returns a list of {key, label, count, tone, hint} ordered fetched→located.
    """
    from django.db.models import Q
    from core import models as m

    A = m.Article.objects
    live = A.exclude(annotation_deferred=True)  # deferred is its own bucket
    # Terminal = annotated-confident or refined (both fully analysed).
    terminal = live.filter(stage__in=[m.Article.STAGE_ANNOTATED, m.Article.STAGE_REFINED])
    no_loc = Q(location__isnull=True) | Q(location='')

    rows = [
        ('fetched', 'Fetched — awaiting analysis', 'muted',
         live.filter(stage=m.Article.STAGE_FETCHED).count(),
         'queued for analyze (fresh live traffic, cloud LLM) or annotate '
         '(historical/backfill, on-prem NLP) — see the coverage table below '
         'for the exact split'),
        ('refine', 'Annotated — awaiting judge', 'muted',
         live.filter(stage=m.Article.STAGE_REFINE).count(),
         'low-confidence classification, queued for the refine stage'),
        ('located', 'Annotated · located', 'ok',
         terminal.filter(location__isnull=False).exclude(location='').count(),
         'geocoded inline — flows on to events'),
        ('no_location', 'Annotated · no location', 'muted',
         terminal.filter(no_loc).count(),
         'analysed but no place resolved — terminal (never aggregates), kept for training'),
        ('deferred', 'Deferred — awaiting (re)annotation', 'warn',
         A.filter(annotation_deferred=True).count(),
         'backfill + reset analysis-failures; parked off the live pipeline'),
    ]
    total = sum(r[3] for r in rows)
    return {
        'total': total,
        'rows': [
            {'key': k, 'label': lbl, 'tone': tone, 'count': n, 'hint': hint,
             'pct': round(100 * n / total, 1) if total else 0.0}
            for (k, lbl, tone, n, hint) in rows
        ],
    }


def llm_flags():
    """Current live/backfill LLM master-switch states for the Actions toggles."""
    from services.runtime_config import llm_flags
    return llm_flags()


# ── Activity-per-month chart (events by category + total articles) ─────────
# SVG rendering lives in admin_charts.py; this section only assembles the
# per-month series the dashboard template needs.

_CHART_MONTHS_BACK = 12 * 10  # 10 years


def _month_buckets(months_back):
    """[(start, end, label), ...] oldest-first UTC calendar-month ranges."""
    now = datetime.now(timezone.utc)
    buckets = []
    year, month = now.year, now.month
    for _ in range(months_back):
        start = datetime(year, month, 1, tzinfo=timezone.utc)
        end = (
            datetime(year + 1, 1, 1, tzinfo=timezone.utc)
            if month == 12
            else datetime(year, month + 1, 1, tzinfo=timezone.utc)
        )
        buckets.append((start, end, start.strftime('%b %Y')))
        month -= 1
        if month == 0:
            month, year = 12, year - 1
    buckets.reverse()
    return buckets


def activity_chart():
    """Two per-month series for the last 10 years, feeding the two charts
    rendered by admin_charts.render_events_chart_svg / render_processing_chart_svg:
    Events (stacked by category) and Articles-by-processing-depth (Annotated
    + Refined, stacked, against a total-ingested reference line) — exact
    counts of what's actually in the database. No deletion/capping task
    exists anywhere in the pipeline (every article is kept as training data —
    see CLAUDE.md), so these are true totals, not a sample or a slice.

    Events are fetched as one ranged query (``category``, ``started_at``
    only) and bucketed in Python — the codebase bans the ``__date`` ORM
    lookup and has no precedent for Mongo ``$group``/``annotate(Count(...))``,
    so per-bucket-loop-in-Python is the established pattern (see e.g.
    evaluate_freshness.py). Articles are counted with one indexed
    ``.count()`` per month bucket instead, since a decade of raw per-source
    ingest is too large to pull into Python for two-field bucketing; Article
    had no standalone index on ``published_on`` before core/migrations 0012
    (only a compound ``(processed_on, published_on)`` one, which doesn't
    serve a ``published_on``-only filter), so this used to be a full
    collection scan per bucket — 0012 also adds ``(published_on,
    importance_score)``, whose prefix now serves the plain range filter.
    """
    from core.models import Article, Event, EventCategory

    buckets = _month_buckets(_CHART_MONTHS_BACK)
    n = len(buckets)
    earliest = buckets[0][0]

    event_counts = [{} for _ in range(n)]
    rows = Event.objects.filter(started_at__gte=earliest).values('category', 'started_at')
    for row in rows:
        ts = row['started_at']
        if ts is None:
            continue
        for i, (start, end, _label) in enumerate(buckets):
            if start <= ts < end:
                counts = event_counts[i]
                counts[row['category']] = counts.get(row['category'], 0) + 1
                break

    # Three counts per bucket (ingested / annotated / refined) instead of one —
    # same per-bucket .count() approach as before, just filtered further, so
    # this stays index-served rather than pulling rows into Python.
    article_counts, annotated_counts, refined_counts = [], [], []
    for start, end, _label in buckets:
        qs = Article.objects.filter(published_on__gte=start, published_on__lt=end)
        article_counts.append(qs.count())
        annotated_counts.append(qs.filter(stage=Article.STAGE_ANNOTATED).count())
        refined_counts.append(qs.filter(stage=Article.STAGE_REFINED).count())

    category_labels = dict(EventCategory.choices)
    categories = [c for c in category_labels if any(b.get(c) for b in event_counts)]
    labels = [label for _start, _end, label in buckets]
    series = {c: [event_counts[i].get(c, 0) for i in range(n)] for c in categories}

    return {
        'labels': labels,
        'categories': [
            {
                'key': c,
                'label': category_labels[c],
                'color': _CATEGORY_COLORS.get(c, '#666'),
                'total': sum(series[c]),
            }
            for c in categories
        ],
        'events_svg': render_events_chart_svg(labels, categories, series, category_labels),
        'processing_svg': render_processing_chart_svg(labels, annotated_counts, refined_counts, article_counts),
        'articles_total': sum(article_counts),
        'annotated_total': sum(annotated_counts),
        'refined_total': sum(refined_counts),
        'annotated_color': _ANNOTATED_COLOR,
        'refined_color': _REFINED_COLOR,
        'articles_color': _ARTICLES_LINE_COLOR,
    }
