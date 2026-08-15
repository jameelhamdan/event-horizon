"""The admin operations dashboard view.

A single server-rendered page under ``/admin/dashboard/``, registered via a
``get_urls`` shim in ``core/admin.py``. GET assembles the page from
``panels.py``; POST delegates to ``actions.py``.
"""

import logging
from datetime import datetime, timedelta, timezone

from django.contrib import admin, messages
from django.shortcuts import render

from core.admin_dashboard.actions import handle_action
from core.admin_dashboard.panels import (
    activity_chart, article_states, coverage, flower_status, forecast_status,
    health_status, llm_flags, llm_status, queue_depths, upcoming,
)

logger = logging.getLogger(__name__)


def dashboard_view(request):
    if request.method == 'POST':
        return handle_action(request)

    # The sections are independent (Mongo, Redis, Flower HTTP, crontab file),
    # so fetch them concurrently — page latency is the slowest source, not the
    # sum. Threads, not an async view: every fetcher is blocking I/O and the
    # ORM is thread-safe with per-thread connections.
    fetchers = {
        'health': health_status,
        'upcoming': upcoming,
        'flower': flower_status,
        'queue_depths': queue_depths,
        'coverage': coverage,
        'article_states': article_states,
        'forecast': forecast_status,
        'llm_status': llm_status,
        'llm_flags': llm_flags,
        'activity_chart': activity_chart,
    }
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=len(fetchers)) as pool:
        futures = {name: pool.submit(fn) for name, fn in fetchers.items()}
    results, errors = {}, {}
    for name, fut in futures.items():
        try:
            results[name] = fut.result()
        except Exception as exc:  # noqa: BLE001
            logger.exception('[dashboard] %s failed', name)
            results[name] = [] if name == 'coverage' else None
            errors[name] = exc
    for name, exc in errors.items():
        messages.warning(request, f'{name} unavailable: {exc}')

    now = datetime.now(timezone.utc)
    context = {
        **admin.site.each_context(request),
        'title': 'Operations Dashboard',
        # Prefills "1. Fetch articles" so the common case (last 14 days, all
        # sources) needs no typing — submit the fields as shown.
        'default_backfill_start': (now - timedelta(days=14)).date().isoformat(),
        'default_backfill_end': now.date().isoformat(),
        **results,
    }
    return render(request, 'admin/dashboard.html', context)
