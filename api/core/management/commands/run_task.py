"""Trigger a background task by name — the cron entry point.

This is the single command ``api/crontab`` invokes for every periodic job.
Cron owns the schedule; this command only resolves a task by name, coerces its
params, and enqueues it on the right queue.

Usage::

    python manage.py run_task <task_name> [key=value ...] \
        [--queue default|heavy-live|heavy-backfill|heavy-refine|heavy-embed|bulk] \
        [--require-flag SETTING_NAME] [--job-timeout SECONDS] [--sync]

Examples::

    python manage.py run_task pipeline_tick_task
    python manage.py run_task dispatch_stage_task stage_name=annotate
    python manage.py run_task generate_newsletter_task --require-flag NEWSLETTER_ENABLED

Params are ``key=value`` pairs, coerced to bool / null / int / float / JSON /
str (in that order). The task's queue is auto-selected via
services.task_registry.queue_for_task unless ``--queue`` overrides it.
``--require-flag`` makes the run a no-op when the named ``settings`` flag is
falsy, so feature-gated tasks can stay in the crontab unconditionally.
"""
import json

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from services.task_registry import queue_for_task, resolve_task


def _coerce(value: str):
    """bool / null / int / float / JSON / str — first that parses wins."""
    low = value.lower()
    if low in ('true', 'false'):
        return low == 'true'
    if low in ('none', 'null'):
        return None
    for cast in (int, float):
        try:
            return cast(value)
        except ValueError:
            pass
    if value[:1] in ('[', '{'):
        try:
            return json.loads(value)
        except ValueError:
            pass
    return value


class Command(BaseCommand):
    help = 'Trigger a background task by name (cron entry point).'

    def add_arguments(self, parser):
        parser.add_argument('task_name', help='Task function name, e.g. pipeline_tick_task')
        parser.add_argument('params', nargs='*', help='key=value task kwargs')
        parser.add_argument(
            '--queue', default=None,
            choices=['default', 'heavy-live', 'heavy-backfill', 'heavy-refine', 'heavy-embed', 'bulk'],
            help='Override the auto-selected queue',
        )
        parser.add_argument('--require-flag', default=None, help='Skip the run unless this settings flag is truthy')
        parser.add_argument('--job-timeout', type=int, default=None, help='Celery task time limit in seconds (-1 for no cap)')
        parser.add_argument('--sync', action='store_true', help='Run inline instead of enqueueing (debugging)')

    def handle(self, *args, **options):
        name = options['task_name']

        flag = options['require_flag']
        if flag and not getattr(settings, flag, False):
            self.stdout.write(f'Skipping {name}: {flag} is disabled.')
            return

        func = resolve_task(name)
        if func is None:
            raise CommandError(f'Unknown task: {name!r}')

        kwargs = {}
        for item in options['params']:
            key, sep, raw = item.partition('=')
            if not sep:
                raise CommandError(f'Bad param {item!r} — expected key=value')
            kwargs[key] = _coerce(raw)

        queue = options['queue'] or queue_for_task(name)

        if options['sync']:
            result = func(**kwargs)
            self.stdout.write(self.style.SUCCESS(f'{name} -> {result!r}'))
            return

        from services.queue import enqueue
        job = enqueue(func, queue=queue, job_timeout=options['job_timeout'], **kwargs)
        job_id = getattr(job, 'id', 'sync')
        self.stdout.write(self.style.SUCCESS(f'Enqueued {name} on {queue} (job {job_id}).'))
