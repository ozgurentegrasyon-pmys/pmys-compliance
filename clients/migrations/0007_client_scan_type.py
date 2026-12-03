from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("clients", "0006_auto_20251001_1212")]
    operations = [
        migrations.AddField(
            model_name="client", name="scan_type", field=models.CharField(default="basic")
        )
    ]
