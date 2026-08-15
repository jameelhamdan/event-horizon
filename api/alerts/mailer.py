"""Business-level email senders for move alerts.

Rendering, delivery, EmailLog bookkeeping, and error swallowing all live in
services/email/mailer.py — these functions only decide the subject line, the
template, and the context.
"""
from django.conf import settings

from services.email.mailer import render_and_send


def send_alert_confirmation_email(sub) -> None:
    """Render and send a move-alert subscription confirmation, then log the result."""
    render_and_send(
        sub.email,
        f'Confirm your {sub.symbol} move alert — {settings.APP_NAME}',
        'alerts/alert_confirm_email',
        {
            'confirm_url': f'{settings.NEWSLETTER_BASE_URL}/markets/alerts/confirm/{sub.token}',
            'symbol': sub.symbol,
            'threshold_pct': sub.threshold_pct,
        },
        email_type='alert_confirm',
    )


def send_move_alert_email(sub, change_pct: float, rationale_text: str, top_events: list[dict]) -> bool:
    """Send a triggered move alert to one subscriber and log the result.
    Returns True on success."""
    unsubscribe_url = f'{settings.NEWSLETTER_BASE_URL}/markets/alerts/unsubscribe/{sub.token}'
    return render_and_send(
        sub.email,
        f"{sub.symbol} moved {change_pct:+.1f}% — here's why",
        'alerts/alert_email',
        {
            'symbol': sub.symbol,
            'change_pct': change_pct,
            'direction': 'up' if change_pct >= 0 else 'down',
            'rationale_text': rationale_text,
            'top_events': top_events,
            'unsubscribe_url': unsubscribe_url,
        },
        email_type='move_alert',
        headers={'List-Unsubscribe': f'<{unsubscribe_url}>'},
    )
