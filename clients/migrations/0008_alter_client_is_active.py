from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("clients", "0007_client_scan_type")]
    operations = [
        migrations.AlterField(
            model_name="client", name="is_active", field=models.BooleanField(default=False)
        )
    ]
