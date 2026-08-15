from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = 'Send a test email through the configured provider to verify delivery end-to-end'

    def add_arguments(self, parser):
        parser.add_argument('to', help='Recipient address')
        parser.add_argument('--from-email', default=None, help='Override DEFAULT_FROM_EMAIL')

    def handle(self, *args, **kwargs):
        from django.conf import settings
        from services.email import get_email_service, EmailError

        to = kwargs['to']
        sender = kwargs['from_email'] or getattr(settings, 'DEFAULT_FROM_EMAIL', '')

        self.stdout.write(f'provider:   {getattr(settings, "EMAIL_PROVIDER", "smtp")}')
        self.stdout.write(f'backend:    {getattr(settings, "EMAIL_BACKEND", "")}')
        self.stdout.write(f'host:       {getattr(settings, "EMAIL_HOST", "")}:{getattr(settings, "EMAIL_PORT", "")}')
        self.stdout.write(f'auth user:  {getattr(settings, "EMAIL_HOST_USER", "") or "(none)"}')
        self.stdout.write(f'from:       {sender}')
        self.stdout.write(f'to:         {to}')

        subject = f'Test email — {settings.APP_NAME}'
        text = f'This is a test email from {settings.APP_NAME}. If you received it, delivery works.'
        html = f'<p>This is a test email from <strong>{settings.APP_NAME}</strong>. If you received it, delivery works.</p>'

        try:
            get_email_service().send(to=to, subject=subject, html=html, text=text, from_email=sender)
        except EmailError as exc:
            raise CommandError(str(exc))

        self.stdout.write(self.style.SUCCESS(f'Sent to {to}'))
