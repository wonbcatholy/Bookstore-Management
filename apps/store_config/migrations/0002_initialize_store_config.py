from django.db import migrations


def initialize_store_config(apps, schema_editor):
    config = apps.get_model("store_config", "StoreConfig")
    config.objects.using(schema_editor.connection.alias).get_or_create(pk=1)


class Migration(migrations.Migration):
    dependencies = [("store_config", "0001_initial")]

    operations = [
        migrations.RunPython(initialize_store_config, migrations.RunPython.noop),
    ]
