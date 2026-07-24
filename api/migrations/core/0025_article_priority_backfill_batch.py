"""Add Article.priority_backfill_batch — cohort tag for the July 2026
forecasting-training priority backfill.

The deferred-annotation backlog (103k articles) is too large to clear in one
day, but only the ~37k articles inside the forecasting model's rolling
FORECAST_TRAIN_WINDOW_DAYS+60 window (~600 days) can affect model training at
all. This field tags the top-10,000-by-Source.weight-then-recency cohort
selected from that window (see 0026) so later phases — refine healing, then
the aggregate sweep, both driven by services.tasks.advance_priority_backfill_task
— can find the same cohort deterministically across however many hours it
takes to drain, regardless of which container picks up the next tick — a
/tmp-file-based id list wouldn't survive a container restart.

Plain CharField (not a JSONField key) so filtering is a simple equality
lookup, same as every other field filter in services/tasks.py — this repo has
no existing precedent for nested JSONField key lookups against
django_mongodb_backend and this isn't the place to introduce one.
"""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0024_taskrun_job_id_idx_article_id_plain_idx'),
    ]

    operations = [
        migrations.AddField(
            model_name='article',
            name='priority_backfill_batch',
            field=models.CharField(max_length=32, null=True, blank=True),
        ),
        migrations.AddIndex(
            model_name='article',
            index=models.Index(fields=['priority_backfill_batch'], name='core_article_prio_batch_idx'),
        ),
    ]
