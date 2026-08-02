from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('misc', '0001_initial'),
    ]

    operations = [
        migrations.AlterField(
            model_name='emaillog',
            name='email_type',
            field=models.CharField(
                max_length=16,
                choices=[
                    ('confirmation', 'Confirmation'),
                    ('newsletter', 'Newsletter'),
                    ('alert_confirm', 'Alert Confirmation'),
                    ('move_alert', 'Move Alert'),
                ],
            ),
        ),
    ]
