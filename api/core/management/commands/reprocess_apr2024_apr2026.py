"""One-off migration: flush all Celery queues, then re-run the full
article -> event flow (annotate -> refine -> aggregate) over Apr 2024 -> Apr
2026, capped at 10k articles, walking forward from the start of the range.

    python manage.py reprocess_apr2024_apr2026 --sync
    python manage.py reprocess_apr2024_apr2026 --sync --skip-purge   # re-run without re-purging queues

Thin wrapper around the existing repair tooling — see CLAUDE.md's Task
execution model and services.tasks.reprocess_corpus_task (scope='everything'
re-annotates every row in range, already-terminal ones included, and the
re-triggered annotate/refine chunks debounce their own aggregate windows —
see services/workflow/events.py).
"""
from datetime import datetime, timezone as dt_timezone

from django.core.management.base import BaseCommand

START_DATE = datetime(2024, 4, 1, tzinfo=dt_timezone.utc)
END_DATE = datetime(2026, 4, 1, tzinfo=dt_timezone.utc)
LIMIT = 10_000
QUEUES = ['default', 'heavy-live', 'heavy-backfill', 'heavy-refine', 'heavy-embed', 'bulk']


class Command(BaseCommand):
    help = 'Flush all queues, then reprocess the article->event flow for Apr 2024 - Apr 2026 (top 10k articles).'

    def add_arguments(self, parser):
        parser.add_argument('--skip-purge', action='store_true', help='Skip flushing the Celery queues')
        parser.add_argument('--sync', action='store_true', help='Run reprocess_corpus_task inline instead of enqueueing on bulk')

    def handle(self, **options):
        if not options['skip_purge']:
            import subprocess
            import sys
            result = subprocess.run(
                [sys.executable, '-m', 'celery', '-A', 'app', 'purge', '-Q', ','.join(QUEUES), '-f'],
                capture_output=True, text=True,
            )
            self.stdout.write(result.stdout)
            if result.returncode != 0:
                self.stdout.write(self.style.ERROR(result.stderr))
        else:
            self.stdout.write('Skipping queue purge.')

        from services.tasks import reprocess_corpus_task

        kwargs = dict(scope='everything', start_date=START_DATE, end_date=END_DATE, limit=LIMIT)
        if options['sync']:
            result = reprocess_corpus_task(**kwargs)
            self.stdout.write(self.style.SUCCESS(f'reprocess_corpus_task -> {result!r}'))
        else:
            from services.queue import enqueue_bulk
            job = enqueue_bulk(reprocess_corpus_task, **kwargs)
            job_id = getattr(job, 'id', 'sync')
            self.stdout.write(self.style.SUCCESS(f'Enqueued reprocess_corpus_task on bulk (job {job_id}).'))
