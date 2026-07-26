"""Corrective re-run of 0026/0027's top-10k priority-backfill selection: both
prior attempts selected zero rows, so BATCH_TAG='fc_train_2026_07' has never
actually been assigned to any article despite three migrations claiming to
do it.

Root cause: 0026/0027 select via ``apps.get_model('core', 'Article')`` (the
standard Django migration pattern for RunPython), which returns the historical
model bound to a plain ``Manager`` — it does not carry the live model's custom
``AliveMongoManager`` (core/models.py). That manager's own get_queryset()
comment explains exactly this pitfall: it does ``exclude(is_deleted=True)``,
not ``filter(is_deleted=False)``, because on this Mongo backend the latter
does not match documents where the field is simply absent rather than
explicitly False. 0026/0027 used exactly that mistake. Every one of the
97k-article deferred/backfill backlog predates the ``is_deleted`` field being
added and has it unset (None, not False) — so their ``filter(is_deleted=False,
...)`` pool query has selected 0 rows every time, and
services.tasks.advance_priority_backfill_task (crontab, every 15 min) has
been correctly finding nothing tagged and no-opping ever since.

This migration is 0026/0027's exact selection, with only that filter fixed
(``.exclude(is_deleted=True)``, matching AliveMongoManager's own convention).
Same BATCH_TAG, deliberately reused: since it currently matches 0 rows,
tagging the corrected selection with it is safe and idempotent, and it means
advance_priority_backfill_task (already scheduled, already on by default via
PRIORITY_BACKFILL_AUTO_ADVANCE) will automatically take these rows through
refine-healing and the final aggregate sweep once annotate drains — no
changes needed to services/tasks.py or the crontab.

Also drops 0026/0027/0028's _flush_heavy_queue() call: the `heavy` Redis
queue it targeted no longer exists post the heavy->4-queue split (see 0028)
— there is nothing left to flush.

Idempotent: no-op if BATCH_TAG has already been assigned to any article
(re-applied migration, or a second deploy).
"""
from datetime import timedelta

from django.db import migrations
from django.utils import timezone

# Deliberately literal, not imported from services.tasks's matching
# PRIORITY_BACKFILL_BATCH_TAG/_TRAIN_WINDOW_DAYS/_DISPATCH_BATCH_SIZE —
# migrations are immutable historical snapshots (same convention as 0026-0028),
# so they hardcode their own values rather than importing live constants that
# application code could later change out from under an already-applied
# migration. Keep these three in sync with services.tasks's copies by hand if
# either ever changes.
BATCH_TAG = 'fc_train_2026_07'
TRAIN_WINDOW_DAYS = 540 + 60  # FORECAST_TRAIN_WINDOW_DAYS + buffer, settings/base.py
TOP_N = 10_000
DISPATCH_BATCH_SIZE = 8  # matches services/stages.py annotate stage chunk_size


def tag_and_dispatch(apps, schema_editor):
    from services.tasks import _dispatch_batches, annotate_deferred_batch_task

    Article = apps.get_model('core', 'Article')
    Source = apps.get_model('core', 'Source')

    if Article.objects.filter(priority_backfill_batch=BATCH_TAG).exists():
        return

    cutoff = timezone.now() - timedelta(days=TRAIN_WINDOW_DAYS)
    weight_by_source = dict(Source.objects.values_list('code', 'weight'))

    pool = list(
        Article.objects.filter(
            annotation_deferred=True, stage='fetched', published_on__gte=cutoff,
        ).exclude(is_deleted=True).values_list(
            'id', 'source_code', 'published_on',
        ).iterator(chunk_size=5000)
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
        ('core', '0028_priority_backfill_fc_train_2026_07_redispatch'),
    ]

    operations = [
        migrations.RunPython(tag_and_dispatch, reverse_code=noop),
    ]
