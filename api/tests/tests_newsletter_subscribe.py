"""Dependency-light self-tests for the newsletter subscribe/confirm flow.

The newsletter is single opt-in: submitting the form makes a subscriber active
immediately, so the next daily send includes them without a confirmation click.
These lock in that behaviour plus the two things it must NOT break — an explicit
unsubscribe stays honoured, and confirmation links already sitting in inboxes
still resolve.

Subscriber.objects is mocked, so no Mongo is needed.

Run standalone:
    DJANGO_SETTINGS_MODULE=settings.base python -m tests.tests_newsletter_subscribe
"""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from tests._runner import bootstrap_django, run

bootstrap_django()


def _sub(email='a@example.com', is_active=False, unsubscribed_at=None, confirmed_at=None):
    return SimpleNamespace(
        email=email, token='tok', is_active=is_active,
        unsubscribed_at=unsubscribed_at, confirmed_at=confirmed_at,
        save=MagicMock(),
    )


def _mock_manager(existing=None, created=None):
    """Patch Subscriber.objects — filter().first() returns *existing*, create()
    returns *created* (defaults to a fresh pending subscriber)."""
    from newsletter.models import Subscriber
    manager = MagicMock()
    manager.filter.return_value.first.return_value = existing
    manager.create.return_value = created if created is not None else _sub()
    return patch.object(Subscriber, 'objects', manager), manager


def _post(data):
    from rest_framework.test import APIRequestFactory
    from api.views.newsletter import SubscribeView
    request = APIRequestFactory().post('/api/newsletter/subscribe/', data, format='json')
    return SubscribeView.as_view()(request)


def _confirm(token='tok'):
    from rest_framework.test import APIRequestFactory
    from api.views.newsletter import ConfirmView
    request = APIRequestFactory().get(f'/api/newsletter/confirm/{token}/')
    return ConfirmView.as_view()(request, token=token)


# ── subscribe ───────────────────────────────────────────────────────────────

def test_new_subscriber_is_active_immediately():
    created = _sub()
    mgr_patch, _ = _mock_manager(existing=None, created=created)
    with mgr_patch, patch('api.views.newsletter.send_confirmation_email') as mail:
        res = _post({'email': 'a@example.com'})

    assert res.status_code == 201
    assert created.is_active is True, 'subscriber must be active without confirming'
    assert created.confirmed_at is not None
    assert created.save.called
    # Still emailed — it is the welcome/receipt and carries the unsubscribe link.
    assert mail.called


def test_resubscribe_after_unsubscribe_reactivates_with_fresh_token():
    from django.utils import timezone
    existing = _sub(is_active=False, unsubscribed_at=timezone.now())
    old_token = existing.token
    mgr_patch, _ = _mock_manager(existing=existing)
    with mgr_patch, patch('api.views.newsletter.send_confirmation_email'):
        res = _post({'email': 'a@example.com'})

    assert res.status_code == 201
    assert existing.is_active is True
    assert existing.unsubscribed_at is None
    # A fresh token invalidates the old unsubscribe link, which would otherwise
    # still be live in an old email and could silently kill the new subscription.
    assert existing.token != old_token


def test_already_active_subscriber_is_not_re_emailed():
    existing = _sub(is_active=True)
    mgr_patch, _ = _mock_manager(existing=existing)
    with mgr_patch, patch('api.views.newsletter.send_confirmation_email') as mail:
        res = _post({'email': 'a@example.com'})

    assert res.status_code == 200
    assert not mail.called, 'must not re-send on a duplicate subscribe'


def test_invalid_email_rejected():
    mgr_patch, _ = _mock_manager()
    with mgr_patch, patch('api.views.newsletter.send_confirmation_email') as mail:
        res = _post({'email': 'not-an-email'})

    assert res.status_code == 400
    assert not mail.called


# ── confirm (legacy links) ──────────────────────────────────────────────────

def test_confirm_activates_a_pending_subscriber():
    from newsletter.models import Subscriber
    sub = _sub(is_active=False)
    manager = MagicMock()
    manager.get.return_value = sub
    with patch.object(Subscriber, 'objects', manager):
        res = _confirm()

    assert res.status_code == 200
    assert sub.is_active is True


def test_confirm_is_idempotent_for_an_already_active_subscriber():
    """Subscribers are active at signup now, so the common case for a clicked
    link is an already-active row — that must read as success, not 404."""
    from newsletter.models import Subscriber
    sub = _sub(is_active=True)
    manager = MagicMock()
    manager.get.return_value = sub
    with patch.object(Subscriber, 'objects', manager):
        res = _confirm()

    assert res.status_code == 200


def test_confirm_does_not_resurrect_an_unsubscribed_row():
    """An old confirmation link must never undo an explicit unsubscribe."""
    from django.utils import timezone
    from newsletter.models import Subscriber
    sub = _sub(is_active=False, unsubscribed_at=timezone.now())
    manager = MagicMock()
    manager.get.return_value = sub
    with patch.object(Subscriber, 'objects', manager):
        res = _confirm()

    assert res.status_code == 410
    assert sub.is_active is False


def test_confirm_unknown_token_is_404():
    from newsletter.models import Subscriber
    manager = MagicMock()
    manager.get.side_effect = Subscriber.DoesNotExist
    with patch.object(Subscriber, 'objects', manager):
        res = _confirm('nope')

    assert res.status_code == 404


_TESTS = [
    test_new_subscriber_is_active_immediately,
    test_resubscribe_after_unsubscribe_reactivates_with_fresh_token,
    test_already_active_subscriber_is_not_re_emailed,
    test_invalid_email_rejected,
    test_confirm_activates_a_pending_subscriber,
    test_confirm_is_idempotent_for_an_already_active_subscriber,
    test_confirm_does_not_resurrect_an_unsubscribed_row,
    test_confirm_unknown_token_is_404,
]


if __name__ == '__main__':
    run(_TESTS)
