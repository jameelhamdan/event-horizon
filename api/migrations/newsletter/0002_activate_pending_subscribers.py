"""Activate every subscriber still stuck at pending.

The newsletter moved from double opt-in to single opt-in (api/views/newsletter.py
::SubscribeView activates on signup). Everyone who subscribed before that and
never clicked the confirmation link is sitting at is_active=False and would
never receive a briefing, even though they asked for one — and until now nothing
was sending briefings at all (there was no send_newsletter_task cron entry), so
"never confirmed" carries no signal about whether they still want it.

Deliberately excludes anyone who explicitly unsubscribed (unsubscribed_at set):
that is a real opt-out and must survive this migration.

Reverse re-pends exactly the rows this activated, identified by
confirmed_at == CONFIRMED_MARKER.
"""

from datetime import datetime, timezone

from django.db import migrations, models

# Sentinel confirmation timestamp so the reverse can find exactly these rows
# rather than de-activating genuinely confirmed subscribers.
CONFIRMED_MARKER = datetime(2026, 8, 14, 0, 0, 0, tzinfo=timezone.utc)


def activate_pending(apps, schema_editor):
    Subscriber = apps.get_model('newsletter', 'Subscriber')
    Subscriber.objects.filter(is_active=False, unsubscribed_at__isnull=True).update(
        is_active=True, confirmed_at=CONFIRMED_MARKER,
    )


def repend(apps, schema_editor):
    Subscriber = apps.get_model('newsletter', 'Subscriber')
    Subscriber.objects.filter(is_active=True, confirmed_at=CONFIRMED_MARKER).update(
        is_active=False, confirmed_at=None,
    )


class Migration(migrations.Migration):

    dependencies = [
        ('newsletter', '0001_initial'),
    ]

    operations = [
        # Single opt-in for every creation path, not just the subscribe view.
        migrations.AlterField(
            model_name='subscriber',
            name='is_active',
            field=models.BooleanField(default=True),
        ),
        migrations.RunPython(activate_pending, repend),
    ]
