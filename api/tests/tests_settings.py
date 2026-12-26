"""Settings parsing: DEBUG=false in the environment must really turn debug off
(it once stayed the string 'false', so production served debug pages).
No database or network.

Run standalone:
    DJANGO_SETTINGS_MODULE=settings.base python -m tests.tests_settings
"""

import os

os.environ['DEBUG'] = 'false'

from tests._runner import bootstrap_django, run  # noqa: E402

_DJANGO_READY = bootstrap_django()


def test_debug_false_is_off():
    from django.conf import settings
    assert settings.DEBUG is False


def test_debug_off_keeps_cors_closed():
    from django.conf import settings
    assert not getattr(settings, 'CORS_ALLOW_ALL_ORIGINS', False)


_TESTS = [test_debug_false_is_off, test_debug_off_keeps_cors_closed]


if __name__ == '__main__':
    run(_TESTS)
