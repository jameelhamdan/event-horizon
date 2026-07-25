"""Re-dispatch for the July 2026 priority-backfill cohort (see 0026/0027)
after the heavy→heavy-live/heavy-backfill/heavy-refine/heavy-embed queue
split: the Redis broker's pending `heavy` list was flushed by hand ahead of
that deploy (queue removed outright, not renamed in place — nothing will
ever consume messages addressed to `heavy` again), so every batch 0026/0027
dispatched that a worker hadn't already popped is gone. The cohort's
Article rows (`priority_backfill_batch='fc_train_2026_07'`) are untouched —
only the in-flight Celery messages were lost — so this is a pure re-dispatch,
not a re-selection: same BATCH_TAG, same rows, onto the queues that now
actually have workers listening (heavy-backfill for annotate, heavy-refine
for the judge), rather than waiting out `advance_priority_backfill_task`'s
next 15-minute tick to notice and recover on its own.

Idempotent the same way 0026/0027 are safe to redo: annotate_deferred_batch_task
skips any id already at a terminal stage with the current ANNOTATOR_VERSION,
and heal_refine_batch_task's refine_articles is safe to re-run — so dispatching
a batch for a row that was actually already processed via some other path
(e.g. this deploy landing after a tick of advance_priority_backfill_task
already caught up) is a harmless no-op, not a correctness risk. Naturally
idempotent on repeat migrate runs too: once every cohort row is terminal
(annotated/refined), both queries below are empty and this dispatches nothing.

After this drains, advance_priority_backfill_task's final branch (unattended,
every 15 min) picks up the aggregate sweep as before — no change to that part.
"""
from django.db import migrations

BATCH_TAG = 'fc_train_2026_07'  # matches 0026/0027 — see those for why literal
DISPATCH_BATCH_SIZE = 8  # matches services/stages.py annotate stage chunk_size


def redispatch(apps, schema_editor):
    from services.tasks import (
        _dispatch_batches,
        annotate_deferred_batch_task,
        heal_refine_batch_task,
    )

    Article = apps.get_model('core', 'Article')

    fetched_ids = list(
        Article.objects.filter(priority_backfill_batch=BATCH_TAG, stage='fetched')
        .values_list('id', flat=True)
    )
    if fetched_ids:
        _dispatch_batches(
            [str(i) for i in fetched_ids], DISPATCH_BATCH_SIZE, annotate_deferred_batch_task,
            queue='heavy-backfill', rehydrate=False,
        )

    refine_ids = list(
        Article.objects.filter(priority_backfill_batch=BATCH_TAG, stage='refine')
        .values_list('id', flat=True)
    )
    if refine_ids:
        _dispatch_batches(
            [str(i) for i in refine_ids], DISPATCH_BATCH_SIZE, heal_refine_batch_task,
            queue='heavy-refine',
        )


def noop(apps, schema_editor):
    # Nothing to reverse — this only re-enqueues Celery work for rows 0026/0027
    # already selected and tagged; no schema or field changes to undo.
    pass


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0027_priority_backfill_fc_train_2026_07_annotate_v2'),
    ]

    operations = [
        migrations.RunPython(redispatch, reverse_code=noop),
    ]
