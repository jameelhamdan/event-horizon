"""Phase 1 of the July 2026 forecasting-training priority backfill: select the
top 10,000 deferred articles (by Source.weight, then recency) inside the
forecasting model's training window, tag them, and dispatch on-prem annotation.

Why this cohort: train_forecast_model_task (services/tasks.py) trains on a
single rolling FORECAST_TRAIN_WINDOW_DAYS (540) + 60-day-buffer window (~600
days back) — of the 103k-article deferred backlog, only ~37k fall inside that
window and can affect model training at all. The other ~66k (older) are
untouched by this backfill.

Why a migration and not reprocess_corpus_task: that task's `limit` slices ids
chronologically week-by-week with no Source.weight ordering, and its
scope='deferred' path never re-aggregates. This reuses the same worker tasks
(annotate_deferred_batch_task, _dispatch_batches) but controls selection order.

DISPATCH_BATCH_SIZE=8 (not reprocess_corpus_task's default 50) matches the
live annotate stage's own chunk_size (services/stages.py) so individual
heavy-queue jobs stay short and live traffic can interleave rather than
queuing behind large batches — worker-heavy has no CPU headroom to spare
(--concurrency × OMP_NUM_THREADS is sized to exactly match the host's logical
core count, docker-compose.yml), and large batches on the same queue as live
traffic cause exactly the kind of head-of-line blocking that stalls live
articles for hours.

This dispatches real Celery work against the heavy queue on apply — deploy
only once reviewed and approved. After deploying, monitor
/admin/dashboard/'s Health section for live-stage staleness while this drains.

Refine-healing and the aggregate sweep are not separate manually-gated
migrations — that shape requires someone to notice the annotate cohort has
drained, deploy the next migration by hand, notice again, then deploy the
last one, which is exactly the sort of manual multi-step gating that quietly
stalls for weeks if nobody's watching closely. Instead,
``services.tasks.advance_priority_backfill_task`` (api/crontab, every 15 min)
auto-advances this exact BATCH_TAG cohort through refine-healing and the
aggregate sweep unattended, once each becomes ready — see its docstring for
the full state machine. One deploy (this migration) is enough to run the
whole thing to completion; nothing further needs to be manually triggered.

Also flushes the `heavy` Redis queue (pending, not-yet-picked-up messages
only) before dispatching, so this cohort's batches are what workers pick up
first on release instead of queuing behind whatever's already sitting on
`heavy` — the whole point of "priority" backfill. Safe to do because the
pipeline is pull-based and self-healing (services/stages.py): anything still
at stage='fetched'/'refine' that gets dropped from the queue is simply
re-selected and re-dispatched by the next pipeline_tick_task tick (its normal
cadence — worst case one cycle's delay, e.g. 30min for annotate), not lost.
Only the *pending* list is touched — tasks a worker has already picked up are
untouched (CELERY_TASK_ACKS_LATE tracks those separately) and finish normally.
Deliberately scoped to `heavy` only, not `default`/`bulk` — no reason to touch
fetch/stream cadence or bulk dispatchers for this.

Idempotent: if BATCH_TAG has already been assigned to any article (re-applied
migration, or a second deploy), this is a no-op — no re-flush, no re-select,
no re-dispatch.
"""
from datetime import timedelta

from django.db import migrations
from django.utils import timezone

# Deliberately literal, not imported from services.tasks's matching
# PRIORITY_BACKFILL_BATCH_TAG/_TRAIN_WINDOW_DAYS/_DISPATCH_BATCH_SIZE —
# migrations are immutable historical snapshots (same convention as every
# other data migration in this directory), so they hardcode their own values
# rather than importing live constants that application code could later
# change out from under an already-applied migration. Keep these three in
# sync with services.tasks's copies by hand if either ever changes.
BATCH_TAG = 'fc_train_2026_07'
TRAIN_WINDOW_DAYS = 540 + 60  # FORECAST_TRAIN_WINDOW_DAYS + buffer, settings/base.py
TOP_N = 10_000
DISPATCH_BATCH_SIZE = 8  # matches services/stages.py annotate stage chunk_size


def _flush_heavy_queue():
    # Same redis client construction as services/streams/base.py — settings
    # has no public REDIS_URL (only the private _REDIS_URL used to build
    # CELERY_BROKER_URL), so read the env var directly like that module does.
    import os

    import redis as redis_lib

    url = os.environ.get('REDIS_URL', 'redis://localhost:6379/0')
    client = redis_lib.from_url(url)
    client.delete('heavy')  # Celery's Redis transport stores a queue's pending
    # messages in a plain list keyed by the queue name — this drops only those
    # (not-yet-claimed) messages, not tasks a worker already popped and is
    # actively running.


def tag_and_dispatch(apps, schema_editor):
    from services.tasks import _dispatch_batches, annotate_deferred_batch_task

    Article = apps.get_model('core', 'Article')
    Source = apps.get_model('core', 'Source')

    if Article.objects.filter(priority_backfill_batch=BATCH_TAG).exists():
        return

    _flush_heavy_queue()

    cutoff = timezone.now() - timedelta(days=TRAIN_WINDOW_DAYS)
    weight_by_source = dict(Source.objects.values_list('code', 'weight'))

    pool = list(
        Article.objects.filter(
            is_deleted=False, annotation_deferred=True,
            stage='fetched', published_on__gte=cutoff,
        ).values_list('id', 'source_code', 'published_on').iterator(chunk_size=5000)
    )
    pool.sort(key=lambda row: (-weight_by_source.get(row[1], 1.0), -row[2].timestamp()))
    selected_ids = [row[0] for row in pool[:TOP_N]]

    for i in range(0, len(selected_ids), 1000):
        Article.objects.filter(pk__in=selected_ids[i:i + 1000]).update(priority_backfill_batch=BATCH_TAG)

    _dispatch_batches(
        [str(i) for i in selected_ids], DISPATCH_BATCH_SIZE, annotate_deferred_batch_task,
        queue='heavy-backfill', rehydrate=False,
    )


def noop(apps, schema_editor):
    # Tagging isn't cleanly reversible (the cohort selection can't be
    # reconstructed after being cleared) and already-dispatched Celery work
    # can't be un-dispatched either.
    pass


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0025_article_priority_backfill_batch'),
    ]

    operations = [
        migrations.RunPython(tag_and_dispatch, reverse_code=noop),
    ]
