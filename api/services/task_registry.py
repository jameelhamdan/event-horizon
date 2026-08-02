"""Task name → callable / default queue — the single source of truth both
``manage.py run_task`` (the cron entry point) and the admin dashboard's
one-click triggers use, so a task can't drift onto a different queue in one
caller and not the other. Pipeline stages pick their own queue in
services/stages.py — pipeline_tick_task and dispatch_stage_task are light
dispatchers and correctly fall through to 'default' here.

HEAVY_TASK_QUEUES: anything that loads a transformer/embedding model (MiniLM,
FinBERT, NER, MarianMT, mDeBERTa) must be listed here, mapped to whichever of
the four heavy-* queues (see docker-compose.yml) matches its model footprint —
each queue's containers are sized for exactly that footprint. BULK_TASKS:
long one-shot jobs or pure dispatchers that fan work out to a heavy-* queue —
never both in the same task.
"""
HEAVY_TASK_QUEUES = {
    # Cloud-LLM prose generation, low-frequency daily jobs — no local model
    # footprint of their own; heavy-embed is a safe low-traffic home for them.
    'refresh_topics_task': 'heavy-embed',
    'discover_topics_task': 'heavy-embed',
    'generate_newsletter_task': 'heavy-embed',
    # Full 168h aggregate sweep — same clustering/embedding work as the
    # 'aggregate' pipeline stage.
    'aggregate_full_task': 'heavy-embed',
}
BULK_TASKS = frozenset({
    'backfill_prices_task',
    'train_forecast_model_task',
    'run_forecast_task',
    'reprocess_corpus_task',
})


def queue_for_task(name: str) -> str:
    if name in BULK_TASKS:
        return 'bulk'
    if name in HEAVY_TASK_QUEUES:
        return HEAVY_TASK_QUEUES[name]
    return 'default'


def resolve_task(name: str):
    """Find a *_task function in services.tasks, newsletter.tasks, or
    alerts.tasks — the same lookup manage.py run_task and the dashboard's
    one-click triggers both use, so an unknown/renamed task fails identically
    everywhere."""
    from newsletter import tasks as newsletter_tasks
    from alerts import tasks as alerts_tasks
    from services import tasks as service_tasks
    for module in (service_tasks, newsletter_tasks, alerts_tasks):
        func = getattr(module, name, None)
        if callable(func):
            return func
    return None
