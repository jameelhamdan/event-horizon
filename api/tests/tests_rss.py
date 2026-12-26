"""Dependency-light self-tests for services/data/rss.py — a feed that refuses the
browser User-Agent is retried once as a feed reader. No database or network.

Run standalone:
    DJANGO_SETTINGS_MODULE=settings.base python -m tests.tests_rss
"""

import datetime
from types import SimpleNamespace
from unittest import mock

from tests._runner import bootstrap_django, run

_DJANGO_READY = bootstrap_django()

from services.data import rss  # noqa: E402

_FEED = b'<rss version="2.0"><channel><title>t</title></channel></rss>'
_SINCE = datetime.datetime(2026, 1, 1, tzinfo=datetime.timezone.utc)


def _response(status):
    response = rss.requests.Response()
    response.status_code, response._content = status, _FEED
    return response


def _fetch(*statuses):
    """Runs one fetch; returns the User-Agents it used and whether it raised."""
    service = rss.RSSService.__new__(rss.RSSService)
    service.source = SimpleNamespace(url='https://example.com/rss', name='x')
    with mock.patch.object(rss.requests, 'get', side_effect=[_response(s) for s in statuses]) as get:
        try:
            list(service.fetch_data(_SINCE))
            failed = False
        except rss.RSSException:
            failed = True
    return [call.kwargs['headers']['User-Agent'] for call in get.call_args_list], failed


def test_accepted_feed_is_fetched_once():
    agents, failed = _fetch(200)
    assert len(agents) == 1 and not failed


def test_refused_feed_is_retried_as_feed_reader():
    for status in (403, 406):
        agents, failed = _fetch(status, 200)
        assert len(agents) == 2 and 'feedreader' in agents[1] and not failed


def test_refused_twice_raises():
    agents, failed = _fetch(403, 403)
    assert len(agents) == 2 and failed


def test_other_errors_are_not_retried():
    agents, failed = _fetch(500)
    assert len(agents) == 1 and failed


_TESTS = [
    test_accepted_feed_is_fetched_once,
    test_refused_feed_is_retried_as_feed_reader,
    test_refused_twice_raises,
    test_other_errors_are_not_retried,
]


if __name__ == '__main__':
    run(_TESTS)
