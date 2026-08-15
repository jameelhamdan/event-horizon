"""Dependency-light self-tests for the email layer — services/email/providers.py
(config validation, silent-console detection, instance caching) and
services/email/mailer.py (send/EmailLog/error-swallow policy shared by the
newsletter and move-alert senders).

The point of most of these is the failure direction: a misconfigured mailer
must never produce a SENT EmailLog row. Nothing here touches Mongo or the
network — EmailLog.objects is mocked, and the provider is a stub.

Run standalone:
    DJANGO_SETTINGS_MODULE=settings.base python -m tests.tests_email
"""

from unittest.mock import MagicMock, patch

from tests._runner import bootstrap_django, run

bootstrap_django()

SMTP_BACKEND = 'django.core.mail.backends.smtp.EmailBackend'
CONSOLE_BACKEND = 'django.core.mail.backends.console.EmailBackend'


class _StubService:
    """Stands in for a BaseEmailService — records sends, optionally raises."""

    def __init__(self, error=None):
        self.error = error
        self.sends = []

    def send(self, **kwargs):
        from services.email.providers import EmailError
        self.sends.append(kwargs)
        if self.error:
            raise EmailError(self.error)


def _mock_email_log():
    """Patch EmailLog.objects.create and return the mock manager."""
    from misc.models import EmailLog
    manager = MagicMock()
    manager.create = MagicMock()
    return patch.object(EmailLog, 'objects', manager), manager


def _logged(manager):
    """The kwargs of the single EmailLog.objects.create call."""
    assert manager.create.call_count == 1, f'expected 1 EmailLog row, got {manager.create.call_count}'
    return manager.create.call_args.kwargs


def _settings(**overrides):
    """Patch settings and clear the provider cache on the way in and out —
    a cached instance captures EMAIL_* at construction time."""
    from services.email.providers import reset_email_service_cache

    class _Ctx:
        def __enter__(self):
            self._patches = [patch(f'django.conf.settings.{k}', v) for k, v in overrides.items()]
            for p in self._patches:
                p.start()
            reset_email_service_cache()
            return self

        def __exit__(self, *exc):
            for p in reversed(self._patches):
                p.stop()
            reset_email_service_cache()
            return False

    return _Ctx()


# ── providers: configuration validation ─────────────────────────────────────

def test_smtp_rejects_relay_without_credentials():
    """A real relay host with no user/password would silently drop everything."""
    from services.email.providers import get_email_service, EmailError
    with _settings(EMAIL_PROVIDER='smtp', EMAIL_BACKEND=SMTP_BACKEND,
                   EMAIL_HOST='smtp.gmail.com', EMAIL_HOST_USER='', EMAIL_HOST_PASSWORD=''):
        try:
            get_email_service()
        except EmailError as exc:
            assert 'EMAIL_HOST_USER' in str(exc)
            return
        raise AssertionError('expected EmailError for a credential-less relay')


def test_smtp_rejects_empty_host():
    from services.email.providers import get_email_service, EmailError
    with _settings(EMAIL_PROVIDER='smtp', EMAIL_BACKEND=SMTP_BACKEND, EMAIL_HOST=''):
        try:
            get_email_service()
        except EmailError as exc:
            assert 'EMAIL_HOST' in str(exc)
            return
        raise AssertionError('expected EmailError for an empty EMAIL_HOST')


def test_smtp_allows_localhost_without_credentials():
    """A local MTA legitimately needs no auth — must not be treated as broken."""
    from services.email.providers import get_email_service
    with _settings(EMAIL_PROVIDER='smtp', EMAIL_BACKEND=SMTP_BACKEND,
                   EMAIL_HOST='localhost', EMAIL_HOST_USER='', EMAIL_HOST_PASSWORD=''):
        svc = get_email_service()
        assert svc is not None


def test_console_backend_is_flagged_and_not_validated():
    """The console backend delivers nothing, so it must be detected — but it is a
    legitimate dev default, so it must not raise."""
    from services.email.providers import get_email_service
    with _settings(EMAIL_PROVIDER='smtp', EMAIL_BACKEND=CONSOLE_BACKEND,
                   EMAIL_HOST='', EMAIL_HOST_USER='', EMAIL_HOST_PASSWORD=''):
        svc = get_email_service()
        assert svc._is_console is True


def test_service_instance_is_cached_per_provider():
    from services.email.providers import get_email_service
    with _settings(EMAIL_PROVIDER='smtp', EMAIL_BACKEND=CONSOLE_BACKEND):
        first = get_email_service()
        assert get_email_service() is first
        assert get_email_service(cached=False) is not first


def test_reset_cache_picks_up_new_settings():
    from services.email.providers import get_email_service
    with _settings(EMAIL_PROVIDER='smtp', EMAIL_BACKEND=CONSOLE_BACKEND):
        first = get_email_service()
    with _settings(EMAIL_PROVIDER='smtp', EMAIL_BACKEND=CONSOLE_BACKEND):
        assert get_email_service() is not first


# ── mailer: send / log policy ───────────────────────────────────────────────

def test_send_and_log_records_sent_row():
    from services.email.mailer import send_and_log
    from misc.models import EmailLog

    svc = _StubService()
    log_patch, manager = _mock_email_log()
    with log_patch:
        ok = send_and_log('a@example.com', 'Subj', '<p>h</p>', 'h',
                          email_type='confirmation', svc=svc)

    assert ok is True
    assert len(svc.sends) == 1
    assert _logged(manager)['status'] == EmailLog.STATUS_SENT


def test_send_failure_is_swallowed_and_logged_failed():
    """A delivery failure must return False and never record a SENT row."""
    from services.email.mailer import send_and_log
    from misc.models import EmailLog

    svc = _StubService(error='smtp exploded')
    log_patch, manager = _mock_email_log()
    with log_patch:
        ok = send_and_log('a@example.com', 'Subj', '<p>h</p>', 'h',
                          email_type='newsletter', svc=svc)

    assert ok is False
    row = _logged(manager)
    assert row['status'] == EmailLog.STATUS_FAILED
    assert 'smtp exploded' in row['error']


def test_provider_construction_error_is_treated_as_a_send_failure():
    """get_email_service() raises on a misconfigured provider. That must be
    caught and logged like any other failure, not escape to the caller."""
    from services.email.mailer import send_and_log
    from services.email.providers import EmailError
    from misc.models import EmailLog

    log_patch, manager = _mock_email_log()
    with log_patch, patch('services.email.mailer.get_email_service',
                          side_effect=EmailError('EMAIL_HOST must be set')):
        ok = send_and_log('a@example.com', 'Subj', '<p>h</p>', 'h', email_type='confirmation')

    assert ok is False
    row = _logged(manager)
    assert row['status'] == EmailLog.STATUS_FAILED
    assert 'EMAIL_HOST' in row['error']


def test_send_and_log_defaults_from_email_to_settings():
    from django.conf import settings
    from services.email.mailer import send_and_log

    svc = _StubService()
    log_patch, _ = _mock_email_log()
    with log_patch:
        send_and_log('a@example.com', 'Subj', '<p>h</p>', 'h', email_type='confirmation', svc=svc)

    assert svc.sends[0]['from_email'] == settings.DEFAULT_FROM_EMAIL


def test_render_and_send_injects_app_name():
    from django.conf import settings
    from services.email.mailer import render_and_send

    svc = _StubService()
    log_patch, _ = _mock_email_log()
    with log_patch, patch('services.email.mailer.render_to_string',
                          side_effect=lambda t, c: f'{t}|{c["app_name"]}') as render:
        render_and_send('a@example.com', 'Subj', 'newsletter/confirm_email', {'confirm_url': 'u'},
                        email_type='confirmation', svc=svc)

    assert [c.args[0] for c in render.call_args_list] == [
        'newsletter/confirm_email.html', 'newsletter/confirm_email.txt',
    ]
    assert svc.sends[0]['html'].endswith(settings.APP_NAME)


# ── the feature senders, end to end against a stub provider ─────────────────

def test_move_alert_renders_real_templates_and_sets_unsubscribe_header():
    from types import SimpleNamespace
    from alerts.mailer import send_move_alert_email

    sub = SimpleNamespace(email='a@example.com', symbol='GC=F', token='tok123')
    svc = _StubService()
    log_patch, manager = _mock_email_log()
    with log_patch, patch('services.email.mailer.get_email_service', return_value=svc):
        ok = send_move_alert_email(sub, 4.2, 'Gold rallied.', [])

    assert ok is True
    sent = svc.sends[0]
    assert 'GC=F' in sent['subject'] and '+4.2%' in sent['subject']
    assert 'tok123' in sent['headers']['List-Unsubscribe']
    # Rendered from the real templates — non-empty both parts.
    assert sent['html'] and sent['text']
    assert _logged(manager)['email_type'] == 'move_alert'


def test_alert_confirmation_renders_real_templates():
    from types import SimpleNamespace
    from alerts.mailer import send_alert_confirmation_email

    sub = SimpleNamespace(email='a@example.com', symbol='SPY', threshold_pct=3.0, token='tok9')
    svc = _StubService()
    log_patch, manager = _mock_email_log()
    with log_patch, patch('services.email.mailer.get_email_service', return_value=svc):
        send_alert_confirmation_email(sub)

    sent = svc.sends[0]
    assert 'tok9' in sent['html']
    assert _logged(manager)['email_type'] == 'alert_confirm'


def test_newsletter_confirmation_renders_real_templates():
    from types import SimpleNamespace
    from services.email.mailer import send_confirmation_email

    sub = SimpleNamespace(email='a@example.com', token='tokN')
    svc = _StubService()
    log_patch, manager = _mock_email_log()
    with log_patch, patch('services.email.mailer.get_email_service', return_value=svc):
        send_confirmation_email(sub)

    assert 'tokN' in svc.sends[0]['html']
    assert _logged(manager)['email_type'] == 'confirmation'


def test_newsletter_email_reuses_the_passed_service():
    """The bulk path builds one provider and threads it through every subscriber."""
    from types import SimpleNamespace
    from services.email.mailer import send_newsletter_email

    sub = SimpleNamespace(email='a@example.com', token='t')
    svc = _StubService()
    log_patch, _ = _mock_email_log()
    with log_patch, patch('services.email.mailer.get_email_service',
                          side_effect=AssertionError('must not build a second provider')):
        ok = send_newsletter_email(svc, sub, 'Daily', '<p>b</p>', 'b',
                                   'from@example.com', 'https://x/unsub/t')

    assert ok is True
    assert svc.sends[0]['headers']['List-Unsubscribe'] == '<https://x/unsub/t>'


_TESTS = [
    test_smtp_rejects_relay_without_credentials,
    test_smtp_rejects_empty_host,
    test_smtp_allows_localhost_without_credentials,
    test_console_backend_is_flagged_and_not_validated,
    test_service_instance_is_cached_per_provider,
    test_reset_cache_picks_up_new_settings,
    test_send_and_log_records_sent_row,
    test_send_failure_is_swallowed_and_logged_failed,
    test_provider_construction_error_is_treated_as_a_send_failure,
    test_send_and_log_defaults_from_email_to_settings,
    test_render_and_send_injects_app_name,
    test_move_alert_renders_real_templates_and_sets_unsubscribe_header,
    test_alert_confirmation_renders_real_templates,
    test_newsletter_confirmation_renders_real_templates,
    test_newsletter_email_reuses_the_passed_service,
]


if __name__ == '__main__':
    run(_TESTS)
