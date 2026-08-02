"""Business-level email senders for move alerts — render, send, and log every
email, same shape as services/email/mailer.py's newsletter senders."""
import logging

from django.conf import settings
from django.template.loader import render_to_string

from services.email.providers import get_email_service, EmailError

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


def send_alert_confirmation_email(sub) -> None:
    """Render and send a subscription confirmation email, then log the result."""
    base_url = getattr(settings, 'NEWSLETTER_BASE_URL', 'http://localhost')
    from_email = getattr(settings, 'DEFAULT_FROM_EMAIL', 'newsletter@localhost')
    confirm_url = f'{base_url}/markets/alerts/confirm/{sub.token}'
    subject = f'Confirm your {sub.symbol} move alert — {settings.APP_NAME}'

    context = {
        'confirm_url': confirm_url, 'app_name': settings.APP_NAME,
        'symbol': sub.symbol, 'threshold_pct': sub.threshold_pct,
    }
    html = render_to_string('alerts/alert_confirm_email.html', context)
    text = render_to_string('alerts/alert_confirm_email.txt', context)

    try:
        get_email_service().send(to=sub.email, subject=subject, html=html, text=text, from_email=from_email)
        _log(sub.email, subject, 'alert_confirm')
    except EmailError as exc:
        logger.error('Failed to send alert confirmation email to %s: %s', sub.email, exc)
        _log(sub.email, subject, 'alert_confirm', error=str(exc))


def send_move_alert_email(sub, change_pct: float, rationale_text: str, top_events: list[dict]) -> bool:
    """Send a triggered move alert to one subscriber and log the result.
    Returns True on success."""
    base_url = getattr(settings, 'NEWSLETTER_BASE_URL', 'http://localhost')
    from_email = getattr(settings, 'DEFAULT_FROM_EMAIL', 'newsletter@localhost')
    unsubscribe_url = f'{base_url}/markets/alerts/unsubscribe/{sub.token}'
    direction = 'up' if change_pct >= 0 else 'down'
    subject = f'{sub.symbol} moved {change_pct:+.1f}% — here\'s why'

    context = {
        'symbol': sub.symbol, 'change_pct': change_pct, 'direction': direction,
        'rationale_text': rationale_text, 'top_events': top_events,
        'app_name': settings.APP_NAME, 'unsubscribe_url': unsubscribe_url,
    }
    html = render_to_string('alerts/alert_email.html', context)
    text = render_to_string('alerts/alert_email.txt', context)

    try:
        get_email_service().send(
            to=sub.email, subject=subject, html=html, text=text, from_email=from_email,
            headers={'List-Unsubscribe': f'<{unsubscribe_url}>'},
        )
        _log(sub.email, subject, 'move_alert')
        return True
    except EmailError as exc:
        logger.error('Failed to send move alert to %s: %s', sub.email, exc)
        _log(sub.email, subject, 'move_alert', error=str(exc))
        return False
