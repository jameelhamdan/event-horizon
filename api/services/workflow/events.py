import logging
import time
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone as dt_timezone

from django.utils import timezone

logger = logging.getLogger(__name__)

# Articles are pre-bucketed into windows this wide (days) before semantic
# sub-clustering, so a multi-day event (published_on spread across a few
# days) can still land in one cluster instead of being split by calendar day.
CLUSTER_DATE_WINDOW_DAYS = 3

# Debounce window for trigger_aggregate_for_articles: a burst of annotate/
# refine chunks landing in the same CLUSTER_DATE_WINDOW_DAYS window coalesces
# into one delayed aggregate_history_window_task instead of one per chunk.
AGGREGATE_TRIGGER_DEBOUNCE_SECONDS = 90
# Backfill/priority-cohort batches aren't date-local (chunked by id or
# weight-rank, not "now"), so a given window's articles can trickle in minutes
# apart across a whole run — a 90s debounce would repeatedly re-fire the same
# window's re-embed+cluster. Backfill has no live-map latency to protect, so
# trade latency for far fewer redundant dispatches.
AGGREGATE_TRIGGER_DEBOUNCE_BACKFILL_SECONDS = 900


def _date_window_key(dt: datetime) -> str:
    """Start-of-window date string for *dt*, chunked in CLUSTER_DATE_WINDOW_DAYS blocks."""
    ordinal = dt.toordinal()
    window_start_ordinal = ordinal - (ordinal % CLUSTER_DATE_WINDOW_DAYS)
    return date.fromordinal(window_start_ordinal).isoformat()


def iter_aggregate_windows(start: datetime, end: datetime, window_days: int = 30):
    """Yield (window_start, window_end) pairs covering [start, end) for
    historical aggregation, with every boundary aligned to the same
    CLUSTER_DATE_WINDOW_DAYS ordinal grid _date_window_key uses — so a
    clustering bucket is never split across two aggregate_events() calls
    (a bucket whose articles straddle a call boundary would cluster
    incompletely on both sides)."""
    def _align_down(dt: datetime) -> datetime:
        ordinal = dt.toordinal() - (dt.toordinal() % CLUSTER_DATE_WINDOW_DAYS)
        d = date.fromordinal(ordinal)
        return datetime(d.year, d.month, d.day, tzinfo=dt.tzinfo)

    step = timedelta(days=max(window_days - window_days % CLUSTER_DATE_WINDOW_DAYS, CLUSTER_DATE_WINDOW_DAYS))
    current = _align_down(start)
    while current < end:
        yield current, min(current + step, end)
        current += step


def trigger_aggregate_for_articles(article_ids: list) -> int:
    """Event-driven aggregate trigger: call right after a chunk of articles
    reaches a terminal, located annotate/refine outcome, so their events
    propagate within AGGREGATE_TRIGGER_DEBOUNCE_SECONDS instead of waiting on
    a periodic scan. This is what makes aggregation not depend on the live
    'aggregate' stage's 30m cadence — that stage (and the daily
    aggregate_full_task sweep) still run as a repair safety net, but are no
    longer the primary path new events arrive through. Historical/backfill
    articles benefit the same way: their published_on windows sit far outside
    the live stage's 72h trailing lookback, so without this they'd only ever
    surface via an explicit aggregate_history_task/reprocess_corpus_task call.

    Looks up each id's published_on, buckets into the same
    CLUSTER_DATE_WINDOW_DAYS-aligned windows aggregate_events clusters within,
    and schedules one debounced aggregate_history_window_task per distinct
    window touched — a Redis marker (services.cache.key_aggregate_trigger)
    skips scheduling a window that already has a pending delayed job, since
    that job reads fresh state from the DB at execution time and will pick up
    these ids too. Returns the number of windows (re-)scheduled.
    """
    from django.conf import settings

    if not article_ids or not settings.TASK_QUEUE_ENABLED:
        # The debounce/delay only means anything against a real Celery broker
        # (countdown is a broker ETA — services.queue.enqueue's sync fallback
        # ignores it and runs immediately). Without this guard, every sync-mode
        # caller (TASK_QUEUE_ENABLED=False is the local/test default) would get
        # a full clustering + inline topic-tag pass as a hidden, surprising-
        # latency side effect of annotate/refine.
        return 0

    # Best-effort: this is a fire-and-forget enhancement over annotate_articles/
    # refine_articles, not core to their job. The real work (bulk_update) already
    # committed before this runs, so a failure here must never mark an otherwise-
    # successful annotate/refine task FAILED and trigger a needless retry.
    try:
        return _schedule_aggregate_windows(article_ids)
    except Exception:
        logger.exception('[aggregate-trigger] failed to schedule for %d article(s)', len(article_ids))
        return 0


def _schedule_aggregate_windows(article_ids: list) -> int:
    from core.models import Article
    from services.cache import cache_get, cache_set, key_aggregate_trigger
    from services.queue import enqueue

    rows = Article.objects.filter(
        id__in=article_ids, processed_on__isnull=False, location__isnull=False,
    ).exclude(location='').values_list('published_on', 'extra_data')

    # Per window: True if ANY contributing article this call is backfill-origin
    # (extra_data.backfill_day set — same marker services.stages._is_backfill
    # uses) — that window gets the longer debounce, since one straggler batch
    # from a live-adjacent day shouldn't force live's short debounce onto a
    # window a slow backfill run keeps touching.
    window_is_backfill: dict[str, bool] = {}
    for published_on, extra_data in rows:
        if published_on is None:
            continue
        window_key = _date_window_key(published_on)
        is_backfill = bool((extra_data or {}).get('backfill_day'))
        window_is_backfill[window_key] = window_is_backfill.get(window_key, False) or is_backfill

    if not window_is_backfill:
        return 0

    from services.tasks import aggregate_history_window_task

    scheduled = 0
    for window_key, is_backfill in window_is_backfill.items():
        cache_key = key_aggregate_trigger(window_key)
        if cache_get(cache_key):
            continue
        debounce = AGGREGATE_TRIGGER_DEBOUNCE_BACKFILL_SECONDS if is_backfill else AGGREGATE_TRIGGER_DEBOUNCE_SECONDS
        cache_set(cache_key, True, timeout=debounce)
        w_start = date.fromisoformat(window_key)
        w_start_dt = datetime(w_start.year, w_start.month, w_start.day, tzinfo=dt_timezone.utc)
        w_end_dt = w_start_dt + timedelta(days=CLUSTER_DATE_WINDOW_DAYS)
        enqueue(
            aggregate_history_window_task, w_start_dt, w_end_dt, True,
            queue='heavy-embed', countdown=debounce,
        )
        scheduled += 1

    if scheduled:
        logger.info('[aggregate-trigger] scheduled %d window(s) for delayed aggregate', scheduled)
    return scheduled


def _aggregate_llm_usage(articles: list) -> dict:
    """Sum token counts from constituent articles, grouped by provider."""
    by_provider: dict[str, dict] = {}
    for a in articles:
        u = getattr(a, 'llm_usage', None) or {}
        if not u or not u.get('provider'):
            continue
        p = u['provider']
        if p not in by_provider:
            by_provider[p] = {'prompt_tokens': 0, 'completion_tokens': 0, 'total_tokens': 0}
        by_provider[p]['prompt_tokens']     += u.get('prompt_tokens', 0)
        by_provider[p]['completion_tokens'] += u.get('completion_tokens', 0)
        by_provider[p]['total_tokens']      += u.get('total_tokens', 0)
    if not by_provider:
        return {}
    return {
        'prompt_tokens':     sum(v['prompt_tokens']     for v in by_provider.values()),
        'completion_tokens': sum(v['completion_tokens'] for v in by_provider.values()),
        'total_tokens':      sum(v['total_tokens']      for v in by_provider.values()),
        'by_provider':       by_provider,
        'article_count':     len(articles),
    }


class _ClusterSummary:
    """Everything derived from one semantic sub-cluster, ready to upsert.

    Splitting this out of the upsert keeps the "what does this group of
    articles mean" arithmetic separate from the "does a row already exist"
    persistence question — the two used to be interleaved in one loop body.
    """

    __slots__ = ('location', 'category', 'started_at', 'content', 'common_fields', 'translations')

    def __init__(self, location, category, started_at, content, common_fields, translations):
        self.location = location
        self.category = category
        self.started_at = started_at
        self.content = content
        self.common_fields = common_fields
        self.translations = translations

    @property
    def upsert_key(self) -> tuple[str, str, str]:
        """Events are keyed on location + category + calendar day."""
        return (self.location, self.category, self.started_at.date().isoformat())


def _resolve_window(hours: int, start: datetime | None, end: datetime | None) -> dict:
    """Article-selection filter for this run: an explicit [start, end) range, or
    the trailing ``hours``. Both range bounds must be given together."""
    if (start is None) != (end is None):
        raise ValueError('aggregate_events: start and end must be given together')
    if start is not None:
        return {'published_on__gte': start, 'published_on__lt': end}
    return {'published_on__gte': timezone.now() - timedelta(hours=hours)}


def _load_window_articles(window: dict) -> list:
    """Located, processed articles in the window.

    defer('content'): the week-wide window can be tens of thousands of rows.
    Only the representative article's content is ever read (a deferred
    per-event load, cheap next to carrying every body around), so deferring it
    keeps the biggest recurring in-memory load off these Article rows.
    """
    from core.models import Article

    articles = list(
        Article.objects.filter(
            processed_on__isnull=False,
            location__isnull=False,
            **window,
        ).exclude(location='').defer('content')
    )
    logger.info('[aggregate] fetched %d located article(s) in window', len(articles))

    skipped_no_location = Article.objects.filter(processed_on__isnull=False, location__isnull=True, **window).count()
    if skipped_no_location:
        logger.info(
            '[aggregate] %d processed article(s) in window have no location — excluded from '
            'events (no location resolved; kept for training).', skipped_no_location,
        )
    return articles


def _prefetch_existing_events(window: dict) -> dict[tuple[str, str, str], 'Event']:  # noqa: F821
    """Every Event already in this window, keyed the same way the per-sub-cluster
    upsert looks them up — replaces N per-sub-cluster "does this event exist"
    queries with a single one. .only() the upsert-key fields: every other field
    the update path writes (title, translations, llm_usage, ...) gets explicitly
    reassigned before save, so leaving them deferred doesn't affect bulk_update.
    """
    from core.models import Event

    existing: dict[tuple[str, str, str], 'Event'] = {}  # noqa: F821
    for ev in Event.objects.filter(**{
        'started_at__gte': window['published_on__gte'],
        **({'started_at__lt': window['published_on__lt']} if 'published_on__lt' in window else {}),
    }).only('location_name', 'category', 'started_at'):
        existing[(ev.location_name, ev.category, ev.started_at.date().isoformat())] = ev
    return existing


def _bucket_articles(articles: list) -> dict[tuple[str, str, str, str], list]:
    """Group by (city, country, category, N-day window) ahead of semantic
    sub-clustering — windowing (not exact calendar day) lets a story that runs
    a few days land in one bucket instead of being split at the day boundary."""
    buckets: dict[tuple[str, str, str, str], list] = defaultdict(list)
    for article in articles:
        llm = (article.extra_data or {}).get('llm', {})
        buckets[(
            llm.get('city') or '',
            llm.get('country') or '',
            article.category or 'general',
            _date_window_key(article.published_on),
        )].append(article)
    logger.info('[aggregate] grouped into %d bucket(s) (window=%dd)', len(buckets), CLUSTER_DATE_WINDOW_DAYS)
    return buckets


def _cluster_buckets(buckets: dict) -> list[list]:
    """Semantically sub-cluster every bucket, returning a flat list of groups.

    One batched embedding pass across every bucket (far cheaper on CPU than one
    encode() call per bucket) — see SemanticClusterer.cluster_many.
    """
    from services.processing.clustering import get_clusterer

    cluster_started = time.monotonic()
    bucket_items = list(buckets.items())
    clustered_per_bucket = get_clusterer().cluster_many([group for _, group in bucket_items])

    sub_groups: list[list] = []
    for i, ((city, country, category_key, window_key), group) in enumerate(bucket_items, start=1):
        clustered = clustered_per_bucket[i - 1]
        logger.info(
            '[aggregate] cluster bucket %d/%d (%s, %s, %s, %s): %d article(s) -> %d sub-cluster(s)',
            i, len(bucket_items), city or '-', country or '-', category_key, window_key,
            len(group), len(clustered),
        )
        sub_groups.extend(clustered)
    logger.info(
        '[aggregate] clustering done: %d bucket(s) -> %d sub-cluster(s) in %.2fs total',
        len(bucket_items), len(sub_groups), time.monotonic() - cluster_started,
    )
    return sub_groups


def _event_translations(representative, location: str) -> dict:
    """Per-language title/location for the event, taken from the representative
    article's own translations."""
    out: dict = {}
    for lang, fields in (getattr(representative, 'translations', {}) or {}).items():
        if not isinstance(fields, dict):
            continue
        lang_location = ', '.join(
            p for p in [fields.get('city') or '', fields.get('country') or ''] if p
        ) or location
        out[lang] = {'title': fields.get('title') or representative.title, 'location_name': lang_location}
    return out


def _summarize_cluster(group: list, position: str) -> '_ClusterSummary | None':
    """Collapse one sub-cluster into the fields an Event row needs.

    Returns None when the group can't become an event (no resolvable location).
    ``position`` is a "3/57"-style label used only for logging.
    """
    from services.forecasting.routing import route_event_to_weighted_symbols, select_route_sentiment

    llm = (group[0].extra_data or {}).get('llm', {})
    location = ', '.join(filter(None, [llm.get('city') or '', llm.get('country') or ''])) or (group[0].location or '')
    if not location:
        logger.debug('[aggregate] skip sub-cluster %s: no resolvable location', position)
        return None

    representative = max(group, key=lambda a: a.event_intensity or 0)

    def _mean(values, digits=4):
        return round(sum(values) / len(values), digits) if values else None

    avg_sentiment = _mean([a.sentiment for a in group if a.sentiment is not None])
    avg_finbert_sentiment = _mean([a.finbert_sentiment for a in group if a.finbert_sentiment is not None])
    base_intensity = _mean([a.event_intensity for a in group if a.event_intensity is not None])
    # Corroboration boost: more articles covering the same event → higher importance.
    corroboration_boost = min(len(group) / 10.0, 1.0) * 0.3
    avg_intensity = round(min((base_intensity or 0) + corroboration_boost, 1.0), 4) if base_intensity is not None else None

    categories = [a.category for a in group if a.category]
    category = max(set(categories), key=categories.count) if categories else 'general'
    sub_categories = sorted({a.sub_category for a in group if a.sub_category})

    # Empty topic_slugs — topics aren't known until the tag stage, which then
    # re-routes with the real slugs (higher signal). This inline pass gives the
    # freshly-created event indicators immediately instead of a tag-cadence gap.
    route_started = time.monotonic()
    affected_indicators = route_event_to_weighted_symbols(
        category, location, [], sub_categories,
        select_route_sentiment(avg_finbert_sentiment, avg_sentiment), intensity=avg_intensity,
    )
    route_elapsed = time.monotonic() - route_started
    if route_elapsed > 0.5:
        logger.warning(
            '[aggregate] sub-cluster %s: routing took %.2fs (location=%s, category=%s)',
            position, route_elapsed, location, category,
        )

    lats = [a.latitude for a in group if a.latitude is not None]
    lngs = [a.longitude for a in group if a.longitude is not None]

    # Fields written on BOTH create and update, defined once so the two paths
    # (and the bulk_update field list) can't silently drift apart. Excluded on
    # purpose: content/location_name/started_at (set-once, only on create) and
    # translations/updated_on (update merges rather than replaces).
    common_fields = {
        'title': representative.title,
        'category': category,
        'latitude': _mean(lats, 6) if lats else representative.latitude,
        'longitude': _mean(lngs, 6) if lngs else representative.longitude,
        'latest_article_at': max(a.published_on for a in group),
        'article_count': len(group),
        'avg_sentiment': avg_sentiment,
        'avg_finbert_sentiment': avg_finbert_sentiment,
        'avg_intensity': avg_intensity,
        'article_ids': [str(a.id) for a in group],
        'source_codes': list({a.source_code for a in group}),
        'sub_categories': sub_categories,
        'affected_indicators': affected_indicators,
        'is_routed': bool(affected_indicators),
        'llm_usage': _aggregate_llm_usage(group),
    }
    return _ClusterSummary(
        location=location,
        category=category,
        started_at=min(a.published_on for a in group),
        content=representative.content,
        common_fields=common_fields,
        translations=_event_translations(representative, location),
    )


def _create_event(summary: '_ClusterSummary', position: str, group_size: int):
    """Create the Event for *summary*, or recover the row a concurrent run
    already created. Returns (event, created) — event is None only when the
    create failed for a real reason and no existing row could be found."""
    from core.models import Event

    try:
        event = Event.objects.create(
            **summary.common_fields,
            content=summary.content,
            location_name=summary.location,
            started_at=summary.started_at,
            translations=summary.translations,
        )
        logger.info(
            '[aggregate] Created  %s [%s] — %d article(s) (sub-cluster %s)',
            summary.location, summary.category, group_size, position,
        )
        return event, True
    except Exception:
        # Usually a concurrent run already created this event — re-fetch and let
        # the caller update it. Log it: if the re-fetch also comes up empty, the
        # create failed for a real reason (validation, connection) and this
        # sub-cluster would otherwise be silently dropped.
        logger.exception(
            '[aggregate] Event create failed for %s [%s] — retrying as update',
            summary.location, summary.category,
        )
        # MongoDB backend has no __date lookup, so match the day by explicit range.
        started_at = summary.started_at
        day_start = datetime(started_at.year, started_at.month, started_at.day, tzinfo=started_at.tzinfo)
        event = Event.objects.filter(
            location_name=summary.location,
            category=summary.category,
            started_at__gte=day_start,
            started_at__lt=day_start + timedelta(days=1),
        ).first()
        if event is None:
            logger.error(
                '[aggregate] sub-cluster %s dropped: create failed and no existing '
                'event found for %s [%s]', position, summary.location, summary.category,
            )
        return event, False


def _apply_update(event, summary: '_ClusterSummary') -> None:
    """Copy a summary onto an existing Event, in place (saved via bulk_update)."""
    for field, value in summary.common_fields.items():
        setattr(event, field, value)
    event.translations = {**(event.translations or {}), **summary.translations}
    event.updated_on = timezone.now()  # bulk_update below bypasses auto_now


def aggregate_events(
    hours: int = 24,
    min_articles: int = 1,
    start: datetime | None = None,
    end: datetime | None = None,
) -> tuple[int, int]:
    """Group processed Articles by (location, category, day) into Events.
    Returns (created_count, updated_count).

    Default window is the trailing ``hours`` (the live pipeline's aggregate
    stage). Pass explicit ``start``/``end`` (both required together) to
    aggregate a historical range instead — used by aggregate_history_window_task
    (one window per call, dispatched by aggregate_history_task) to surface
    backfilled articles as Events, which the trailing window can never reach.
    Safe to re-run over the same range: the upsert is keyed on
    (location_name, category, calendar day).

    Pipeline: window → load articles → bucket → semantic sub-cluster →
    summarize each cluster → upsert. Each step is its own function above.
    """
    from core.models import Event

    run_started = time.monotonic()
    window = _resolve_window(hours, start, end)
    if start is not None:
        logger.info('[aggregate] starting run: window=[%s, %s) min_articles=%d', start, end, min_articles)
    else:
        logger.info(
            '[aggregate] starting run: hours=%d min_articles=%d lookback=%s',
            hours, min_articles, window['published_on__gte'],
        )

    articles = _load_window_articles(window)
    if not articles:
        logger.info('[aggregate] no located articles — nothing to do')
        return 0, 0

    existing_events = _prefetch_existing_events(window)
    sub_groups = _cluster_buckets(_bucket_articles(articles))

    created_count = updated_count = 0
    events_to_update: dict = {}
    # bulk_update field list, derived from common_fields on first update so it
    # can't drift from what _apply_update actually writes (+ the two fields it
    # handles specially). Captured in-loop; only read when non-empty.
    update_field_names: list[str] = []

    for gi, group in enumerate(sub_groups, start=1):
        position = f'{gi}/{len(sub_groups)}'
        if gi == 1 or gi % 25 == 0:
            logger.info('[aggregate] processing sub-cluster %s', position)

        if len(group) < min_articles:
            logger.debug('[aggregate] skip sub-cluster %s: below min_articles (%d)', position, len(group))
            continue

        summary = _summarize_cluster(group, position)
        if summary is None:
            continue

        event = existing_events.get(summary.upsert_key)
        created = False
        if event is None:
            event, created = _create_event(summary, position, len(group))
            if created:
                created_count += 1
                existing_events[summary.upsert_key] = event

        if not created and event is not None:
            _apply_update(event, summary)
            if not update_field_names:
                update_field_names = list(summary.common_fields) + ['translations', 'updated_on']
            events_to_update[event.pk] = event
            updated_count += 1
            logger.info(
                '[aggregate] Updated  %s [%s] — %d article(s) (sub-cluster %s)',
                summary.location, summary.category, len(group), position,
            )

    if events_to_update:
        Event.objects.bulk_update(list(events_to_update.values()), update_field_names, batch_size=500)

    logger.info(
        '[aggregate] run complete: created=%d updated=%d in %.2fs total',
        created_count, updated_count, time.monotonic() - run_started,
    )
    return created_count, updated_count


def pipeline_coverage() -> list[dict]:
    """Per-stage count of records pending at a step + a sample error.

    Built directly from the stage registry (services/stages.py): each row's
    ``need`` comes from the stage's own ``pending_count`` — the SAME predicate
    the tick dispatcher uses — so the displayed count, the Reprocess button's
    effect, and what the cron actually dispatches cannot drift apart.

    Returns one dict per row: {stage, model, label, need, age, action,
    error_sample, last_dispatch}. ``need`` is the total pending; ``age`` is the
    same set bucketed by how long it's been waiting (<1h / 1h-24h / 24h-1w / >1w,
    from services.stages.stage_age_buckets — None for stages without a queryset).
    ``action`` is the stage name posted back to admin_dashboard.actions._handle_reprocess
    (None for informational rows).
    """
    from core.models import Article, Event
    from services.stages import REGISTRY, last_dispatched_at, stage_age_buckets

    def _err_sample(model, stage_key):
        try:
            row = model.objects.filter(**{f'stage_status__{stage_key}__ok': False}).only('stage_status').first()
            if row:
                return ((row.stage_status or {}).get(stage_key) or {}).get('error')
        except Exception:  # noqa: BLE001 — nested JSON lookup may be unsupported
            pass
        return None

    _models = {'article': Article, 'event': Event}

    out: list[dict] = []
    for stage in REGISTRY.values():
        error_sample = None
        if stage.error_stage_key and stage.model in _models:
            error_sample = _err_sample(_models[stage.model], stage.error_stage_key)
        last = last_dispatched_at(stage)
        # fetch re-fetches every enabled source each cadence (not a stuck-records
        # set) and aggregate is a singleton (no per-record queue). Show both for
        # visibility, but as informational rows: no age buckets, no Reprocess
        # button, and no pending backlog (aggregate → "—"; fetch → source count).
        informational = stage.singleton or not stage.coverage
        enabled = stage.enabled()
        out.append({
            'stage': stage.name, 'model': stage.model, 'label': stage.label,
            'need': None if stage.singleton else (stage.pending_count() if enabled else 0),
            'age': None if informational else (stage_age_buckets(stage) if enabled else None),
            'action': None if informational else (stage.name if enabled else None),
            'error_sample': error_sample,
            'last_dispatch': last,
        })

    return out
