"""Re-run of 0026's top-10k priority-backfill selection: 0026 shipped before
the annotation_deferred backlog existed (0 rows matched
stage='fetched' + annotation_deferred=True at the time it ran, so it tagged
and dispatched nothing). The backlog now exists (~97k articles fetch-only
backfilled, ~37k inside the forecasting model's ~600-day training window) —
this migration is 0026's exact operation, unchanged, run again now that
there's actually something to select from.

Same guard, same idempotency: reuses BATCH_TAG='fc_train_2026_07' (0026 left
it unused on every row) and no-ops if anything is ever tagged with it, so
this stays safe to leave applied.

Once dispatched, services.tasks.advance_priority_backfill_task (crontab,
every 15 min, gated by PRIORITY_BACKFILL_AUTO_ADVANCE) takes the cohort the
rest of the way unattended: refine-healing once annotate drains, then a
final aggregate sweep once refine drains too — no further manual steps.
annotate_articles/refine_articles now also trigger a debounced per-window
aggregate as each batch completes (services.workflow.events.
trigger_aggregate_for_articles — backfill-origin articles get a 15min
debounce rather than live's 90s, see that module), but only for the terminal
outcome each function actually reaches: annotate's trigger fires for its
confidently-annotated (stage='annotated') subset only, never for rows it
escalates to stage='refine' — those are not-yet-judged and must not cluster
on unrefined values, which is exactly why advance_priority_backfill_task
above stays strictly sequential (annotate fully drained before refine
starts, refine fully drained before the final sweep). refine's trigger then
covers that subset once it's actually judged. So confidently-annotated
articles' events can appear well before advance_priority_backfill_task's
final sweep; escalated ones still wait for refine to judge them.

Deploy only once reviewed — applying this migration dispatches real Celery
work against the `heavy` queue (~1,250 batches of 8, matching the live
annotate stage's chunk size so this cohort interleaves with live traffic
instead of blocking it — see 0026 for why 8, not reprocess_corpus_task's
default 50). Also flushes `heavy`'s pending (not-yet-claimed) Redis messages
first, same as 0026, so this cohort's batches are what workers pick up first
on release rather than queuing behind whatever's already sitting there —
safe because the pipeline is pull-based and self-healing (anything dropped is
simply re-selected by the next pipeline_tick_task tick). After deploying,
monitor /admin/dashboard/'s Health section for live-stage staleness while
this drains.
"""
from datetime import timedelta

from django.db import migrations
from django.utils import timezone

# Deliberately literal, not imported from services.tasks's matching
# PRIORITY_BACKFILL_BATCH_TAG/_TRAIN_WINDOW_DAYS/_DISPATCH_BATCH_SIZE —
# migrations are immutable historical snapshots (same convention as every
# other data migration in this directory, see 0026), so they hardcode their
# own values rather than importing live constants that application code
# could later change out from under an already-applied migration. Keep these
# three in sync with services.tasks's copies by hand if either ever changes.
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
        ('core', '0026_priority_backfill_fc_train_2026_07_annotate'),
    ]

    operations = [
        migrations.RunPython(tag_and_dispatch, reverse_code=noop),
    ]
