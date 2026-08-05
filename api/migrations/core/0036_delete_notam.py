"""Remove the NOTAM feature. Its upstream data source (aviationweather.gov) dropped
NOTAM data entirely in Jul 2026 and the stream has been disabled since, so both models
carry only stale, unused rows. Dropping them from Django state; the underlying Mongo
collections (if any documents remain) become orphaned and can be dropped manually.
"""
from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0035_retrain_and_refresh_forecasts'),
    ]

    operations = [
        migrations.DeleteModel(name='NotamRecord'),
        migrations.DeleteModel(name='NotamZone'),
    ]
