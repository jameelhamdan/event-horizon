"""Business-level email senders — render, send, and log every email.

Every outbound email in the project goes through ``send_and_log`` (or
``render_and_send`` on top of it), so the send/EmailLog/error-swallow policy
lives in exactly one place. Feature-specific senders (newsletter below, move
alerts in ``alerts/mailer.py``) only build a subject, a template name, and a
context.
"""
import logging

from django.conf import settings
from django.template.loader import render_to_string

from services.email.providers import get_email_service, EmailError, BaseEmailService

logger = logging.getLogger(__name__)


def _log(to: str, subject: str, email_type: str, *, error: str = '') -> None:
    from misc.models import EmailLog
    EmailLog.objects.create(
        to=to,
        subject=subject,
        email_type=email_type,
        status=EmailLog.STATUS_FAILED if error else EmailLog.STATUS_SENT,
        error=error,
    )


def send_and_log(
    to: str,
    subject: str,
    html: str,
    text: str,
    *,
    email_type: str,
    headers: dict | None = None,
    from_email: str | None = None,
    svc: BaseEmailService | None = None,
) -> bool:
    """Send one already-rendered email and write an EmailLog row. True on success.

    Delivery failures are logged, recorded as a FAILED EmailLog row, and
    reported via the return value rather than raised — one bad recipient must
    not abort a bulk send.

    ``get_email_service()`` is called *inside* the guarded block on purpose: a
    misconfigured provider raises EmailError at construction, and that is a
    delivery failure like any other from a caller's point of view. Pass ``svc``
    to reuse one instance across a loop (and to surface a config error up-front,
    before any per-recipient state changes — see services/newsletter/sender.py).
    """
    sender = from_email or settings.DEFAULT_FROM_EMAIL
    try:
        service = svc or get_email_service()
        service.send(
            to=to,
            subject=subject,
            html=html,
            text=text,
            from_email=sender,
            headers=headers,
        )
    except EmailError as exc:
        logger.error('Failed to send %s email to %s: %s', email_type, to, exc)
        _log(to, subject, email_type, error=str(exc))
        return False

    _log(to, subject, email_type)
    return True


def render_and_send(
    to: str,
    subject: str,
    template: str,
    context: dict,
    *,
    email_type: str,
    headers: dict | None = None,
    from_email: str | None = None,
    svc: BaseEmailService | None = None,
) -> bool:
    """Render ``{template}.html`` + ``{template}.txt``, then send and log.

    ``context`` is augmented with ``app_name``, which every email template uses.
    """
    context = {'app_name': settings.APP_NAME, **context}
    return send_and_log(
        to,
        subject,
        render_to_string(f'{template}.html', context),
        render_to_string(f'{template}.txt', context),
        email_type=email_type,
        headers=headers,
        from_email=from_email,
        svc=svc,
    )


def send_confirmation_email(sub) -> None:
    """Send the newsletter welcome/receipt email, then log the result.

    The newsletter is single opt-in (see api/views/newsletter.py::SubscribeView),
    so this is a welcome, not a gate — the subscriber is already active. It still
    carries a one-click unsubscribe (link + List-Unsubscribe header), which is
    what makes sending without a confirmation step legitimate.
    """
    unsubscribe_url = f'{settings.NEWSLETTER_BASE_URL}/newsletter/unsubscribe/{sub.token}'
    render_and_send(
        sub.email,
        f"You're subscribed — {settings.APP_NAME}",
        'newsletter/confirm_email',
        {
            'base_url': settings.NEWSLETTER_BASE_URL,
            'unsubscribe_url': unsubscribe_url,
        },
        email_type='confirmation',
        headers={'List-Unsubscribe': f'<{unsubscribe_url}>'},
    )


def send_newsletter_email(
    email_svc: BaseEmailService,
    sub,
    subject: str,
    html: str,
    text: str,
    from_email: str,
    unsubscribe_url: str,
) -> bool:
    """Send a newsletter to one subscriber and log the result. Returns True on success.

    Takes pre-rendered html/text: the body is Markdown converted once per
    newsletter by services/newsletter/sender.py, not a plain template render.
    """
    return send_and_log(
        sub.email,
        subject,
        html,
        text,
        email_type='newsletter',
        headers={'List-Unsubscribe': f'<{unsubscribe_url}>'},
        from_email=from_email,
        svc=email_svc,
    )
