from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("clients", "0020_client_scan_summary")]
    operations = [
        migrations.AddField(
            model_name="client",
            name="scan_progress",
            field=models.CharField(blank=True, default="", max_length=180),
        ),
    ]
