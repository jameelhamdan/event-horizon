"""
Multi-provider email service.

Configure via settings (or .env):
  EMAIL_PROVIDER          'smtp' (default) or 'ses'

SMTP (used when EMAIL_PROVIDER=smtp — the production path here, a Gmail relay):
  EMAIL_BACKEND           django.core.mail.backends.smtp.EmailBackend to actually
                          deliver. The default is the *console* backend, which
                          prints to stdout and delivers nothing — dev only.
  EMAIL_HOST, EMAIL_PORT, EMAIL_USE_TLS
  EMAIL_HOST_USER, EMAIL_HOST_PASSWORD
  DEFAULT_FROM_EMAIL      Must be the Gmail account itself or an address it has
                          verified under "Send mail as" — Gmail silently rewrites
                          the From header otherwise.

AWS SES (used when EMAIL_PROVIDER=ses):
  AWS_SES_ACCESS_KEY_ID   AWS access key with ses:SendRawEmail permission
  AWS_SES_SECRET_KEY      AWS secret access key
  AWS_SES_REGION          SES region, e.g. 'eu-west-1' (default: 'us-east-1')
  DEFAULT_FROM_EMAIL      Verified sender address

Usage:
    from services.email import get_email_service

    svc = get_email_service()
    svc.send(
        to='user@example.com',
        subject='Hello',
        html='<p>Hello</p>',
        text='Hello',
    )
"""
import logging
from abc import ABC, abstractmethod
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from functools import lru_cache

from django.conf import settings

logger = logging.getLogger(__name__)


class EmailError(Exception):
    pass


class BaseEmailService(ABC):
    @abstractmethod
    def send(
        self,
        to: str,
        subject: str,
        html: str,
        text: str,
        from_email: str | None = None,
        headers: dict | None = None,
    ) -> None:
        """Send a single email with HTML + plain-text alternatives."""


class SESEmailService(BaseEmailService):
    """
    AWS SES provider using boto3 send_raw_email.

    Sends a MIME multipart/alternative message (text + html) directly via the
    SES API — no SMTP relay needed.
    """

    def __init__(self) -> None:
        import boto3

        access_key = getattr(settings, 'AWS_SES_ACCESS_KEY_ID', '')
        secret_key = getattr(settings, 'AWS_SES_SECRET_KEY', '')
        region = getattr(settings, 'AWS_SES_REGION', 'eu-north-1')

        if not access_key or not secret_key:
            raise EmailError(
                'AWS_SES_ACCESS_KEY_ID and AWS_SES_SECRET_KEY must be set '
                'when EMAIL_PROVIDER=ses'
            )

        self._client = boto3.client(
            'ses',
            region_name=region,
            aws_access_key_id=access_key,
            aws_secret_access_key=secret_key,
        )
        self._default_from = getattr(settings, 'DEFAULT_FROM_EMAIL', '')

    def send(
        self,
        to: str,
        subject: str,
        html: str,
        text: str,
        from_email: str | None = None,
        headers: dict | None = None,
    ) -> None:
        sender = from_email or self._default_from
        if not sender:
            raise EmailError('No from_email provided and DEFAULT_FROM_EMAIL is not set.')

        msg = MIMEMultipart('alternative')
        msg['Subject'] = subject
        msg['From'] = sender
        msg['To'] = to
        if headers:
            for key, value in headers.items():
                msg[key] = value

        msg.attach(MIMEText(text, 'plain', 'utf-8'))
        msg.attach(MIMEText(html, 'html', 'utf-8'))

        try:
            self._client.send_raw_email(
                Source=sender,
                Destinations=[to],
                RawMessage={'Data': msg.as_string()},
            )
        except Exception as exc:
            logger.error('SES send_raw_email failed to %s: %s', to, exc)
            raise EmailError(f'SES error: {exc}') from exc


class SMTPEmailService(BaseEmailService):
    """
    SMTP provider using Django's built-in email backend (Gmail relay in prod).

    Validates its own configuration up front so a misconfigured deployment fails
    visibly on the first send instead of quietly discarding every email: the
    console backend accepts anything and delivers nothing, which callers would
    otherwise record as a successful send in EmailLog.
    """

    def __init__(self) -> None:
        from django.core.mail import get_connection

        backend = getattr(settings, 'EMAIL_BACKEND', '')
        self._is_console = 'console' in backend or 'dummy' in backend or 'locmem' in backend

        if self._is_console:
            logger.warning(
                'EMAIL_BACKEND=%s — emails are printed to stdout, NOT delivered. '
                'Set EMAIL_BACKEND=django.core.mail.backends.smtp.EmailBackend to send for real.',
                backend,
            )
        else:
            host = getattr(settings, 'EMAIL_HOST', '')
            user = getattr(settings, 'EMAIL_HOST_USER', '')
            password = getattr(settings, 'EMAIL_HOST_PASSWORD', '')
            if not host:
                raise EmailError('EMAIL_HOST must be set when EMAIL_PROVIDER=smtp')
            if host not in ('localhost', '127.0.0.1') and not (user and password):
                raise EmailError(f'EMAIL_HOST_USER and EMAIL_HOST_PASSWORD must be set to relay through {host}')

        # One connection object shared across a run — a newsletter send loops over
        # every subscriber with the same service instance.
        self._connection = get_connection()

    def send(
        self,
        to: str,
        subject: str,
        html: str,
        text: str,
        from_email: str | None = None,
        headers: dict | None = None,
    ) -> None:
        from django.core.mail import EmailMultiAlternatives

        sender = from_email or getattr(settings, 'DEFAULT_FROM_EMAIL', 'newsletter@localhost')
        try:
            msg = EmailMultiAlternatives(
                subject=subject,
                body=text,
                from_email=sender,
                to=[to],
                headers=headers or {},
                connection=self._connection,
            )
            msg.attach_alternative(html, 'text/html')
            sent = msg.send()
        except Exception as exc:
            logger.error('SMTP send failed to %s: %s', to, exc)
            raise EmailError(f'SMTP error: {exc}') from exc

        if not sent:
            raise EmailError(f'SMTP backend accepted 0 messages for {to}')


def _build_service(provider: str) -> BaseEmailService:
    if provider == 'ses':
        return SESEmailService()
    return SMTPEmailService()


@lru_cache(maxsize=None)
def _cached_service(provider: str) -> BaseEmailService:
    return _build_service(provider)


def get_email_service(*, cached: bool = True) -> BaseEmailService:
    """Return the configured email provider (smtp or ses).

    Raises EmailError if the provider is misconfigured — constructing a service
    validates its own settings (see SMTPEmailService), so callers must treat
    this call as fallible, not just ``.send()``.

    The instance is cached per provider by default: both services do real setup
    work in ``__init__`` (an SMTP connection object, a boto3 SES client) that is
    wasteful to redo for every single email. This is safe to hold across a
    long-lived worker — Django's SMTP backend reopens a closed connection on
    each ``send_messages`` batch. Pass ``cached=False`` to force a fresh
    instance, and call ``reset_email_service_cache()`` after changing any
    EMAIL_* setting at runtime (tests do this).
    """
    provider = getattr(settings, 'EMAIL_PROVIDER', 'smtp')
    if not cached:
        return _build_service(provider)
    return _cached_service(provider)


def reset_email_service_cache() -> None:
    """Drop the cached provider instance(s) — call after changing EMAIL_* settings."""
    _cached_service.cache_clear()
