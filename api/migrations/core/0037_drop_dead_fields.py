"""Drop four fields that no code reads or writes.

``Event.router_source`` / ``Forecast.router_source`` — provenance for which
router produced ``affected_indicators``, back when an LLM router existed
alongside the deterministic one. The LLM router was removed long ago; every
writer since has hardcoded 'rules' and every reader filtered on 'rules', so the
column carried exactly one value and the ``router=`` parameter threaded through
features/training/backtest/evaluate could only ever select "everything". Both
the field and that parameter go here.

``Article.related`` — a self-FK no pipeline code ever set. It was reachable only
as an editable widget in the Django admin (``autocomplete_fields``), which made
it worse than unused: settable, with nothing downstream reading it.

``Article.entities`` — already annotated in the model as "unused — retained for
schema stability; not populated". Nothing has written it since NER output
started going straight to the geocoder.

Dropping a field is metadata-only for existing Mongo documents — the stored keys
stay on disk until a document is next written, and Django simply stops mapping
them. No data that anything reads is lost.
"""

from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0036_delete_notam'),
    ]

    operations = [
        migrations.RemoveField(model_name='event', name='router_source'),
        migrations.RemoveField(model_name='forecast', name='router_source'),
        migrations.RemoveField(model_name='article', name='related'),
        migrations.RemoveField(model_name='article', name='entities'),
    ]
