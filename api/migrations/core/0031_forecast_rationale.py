"""Add Forecast.rationale — a plain-English driver summary generated per symbol
by services/forecasting/rationale.py, so the Markets UI can explain a forecast
in a sentence instead of only numbers.
"""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0030_deprioritize_btc_reroute_eurusd'),
    ]

    operations = [
        migrations.AddField(
            model_name='forecast',
            name='rationale',
            field=models.TextField(blank=True, default=''),
        ),
    ]
