"""Retire the draft state — every newsletter is public on generate.

`status` used to serve two jobs: the email send lifecycle *and* a visibility
gate, because the public list/latest endpoints filtered on `status='sent'`.
That made a briefing invisible on the site until an email run had completed
successfully, and left every never-sent one stranded at 'draft' forever.

Visibility is now unconditional (api/views/newsletter.py) and `status` tracks
sending only, so 'draft' has no meaning left. This flips every existing draft to
'published', the state the generator now writes.

Reverse restores 'draft' for anything still unsent.
"""

from django.db import migrations, models


def publish_drafts(apps, schema_editor):
    DailyNewsletter = apps.get_model('newsletter', 'DailyNewsletter')
    DailyNewsletter.objects.filter(status='draft').update(status='published')


def unpublish(apps, schema_editor):
    DailyNewsletter = apps.get_model('newsletter', 'DailyNewsletter')
    DailyNewsletter.objects.filter(status='published').update(status='draft')


class Migration(migrations.Migration):

    dependencies = [
        ('newsletter', '0002_activate_pending_subscribers'),
    ]

    operations = [
        migrations.AlterField(
            model_name='dailynewsletter',
            name='status',
            field=models.CharField(
                choices=[
                    ('published', 'Published'),
                    ('sending', 'Sending'),
                    ('sent', 'Sent'),
                    ('error', 'Error'),
                ],
                default='published',
                max_length=16,
            ),
        ),
        migrations.RunPython(publish_drafts, unpublish),
    ]
