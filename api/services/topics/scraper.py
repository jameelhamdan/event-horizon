"""
Topic scraper orchestrator.

Fetches topics from Wikipedia's Portal:Current_events (last N days).
Configure the lookback window via TOPIC_SOURCES_DAYS env var (default: 30).
"""
import logging
import os

from services.topics.dedup import deduplicate_topics
from services.topics.sources.current_events import WikipediaCurrentEventsAdapter
from services.topics.types import TopicDict

logger = logging.getLogger(__name__)


def scrape_all_topics(num_days: int | None = None) -> list[TopicDict]:
    days = num_days if num_days is not None else int(os.getenv('TOPIC_SOURCES_DAYS', '30'))
    adapter = WikipediaCurrentEventsAdapter(num_days=days)

    try:
        topics = adapter.fetch()
        logger.info('[topics] %s → %d topic(s)', adapter.source_id, len(topics))
    except Exception as e:
        logger.exception('[topics] %s failed: %s', adapter.source_id, e)
        return []

    if not topics:
        return []

    merged = deduplicate_topics(topics)
    logger.info('[topics] scrape_all: %d raw → %d after dedup', len(topics), len(merged))
    return merged
