"""Queue order and the free-model probe. No database, broker or network.

Run standalone:
    DJANGO_SETTINGS_MODULE=settings.base python -m tests.tests_queue_order
"""

from types import SimpleNamespace
from unittest.mock import patch

from tests._runner import bootstrap_django, run

_DJANGO_READY = bootstrap_django()


def _cycle():
    from django.conf import settings
    from kombu.utils.scheduling import cycle_by_name
    cycle = cycle_by_name(settings.CELERY_BROKER_TRANSPORT_OPTIONS['queue_order_strategy'])()
    cycle.update({'heavy-refine', 'heavy-live', 'heavy-backfill'})
    return cycle


def test_live_queue_always_first():
    cycle = _cycle()
    for used in ('heavy-live', 'heavy-refine', 'heavy-live', 'heavy-backfill'):
        assert cycle.consume(3)[0] == 'heavy-live'
        cycle.rotate(used)


def test_other_queues_take_turns():
    cycle = _cycle()
    second = cycle.consume(3)[1]
    cycle.rotate(second)
    assert cycle.consume(3)[1] != second
    assert cycle.consume(3)[2] == second


def test_probe_leaves_room_for_reasoning():
    from services.llm import discovery
    reply = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content='OK'))])
    with patch('openai.OpenAI') as client:
        create = client.return_value.chat.completions.create
        create.return_value = reply
        assert discovery._probe('m', 'k') == 'OK'
    assert create.call_args.kwargs['max_tokens'] >= 512


_TESTS = [test_live_queue_always_first, test_other_queues_take_turns, test_probe_leaves_room_for_reasoning]


if __name__ == '__main__':
    run(_TESTS)
