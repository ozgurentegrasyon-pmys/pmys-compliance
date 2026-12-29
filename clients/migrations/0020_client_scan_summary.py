from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("clients", "0019_client_settings_delivery")]
    operations = [
        migrations.AddField(
            model_name="client",
            name="last_scan_summary",
            field=models.CharField(blank=True, default="", max_length=300),
        ),
        migrations.AddField(
            model_name="client",
            name="last_scan_files",
            field=models.PositiveIntegerField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="client",
            name="last_scan_findings",
            field=models.PositiveIntegerField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="client",
            name="last_scan_errors",
            field=models.PositiveIntegerField(blank=True, null=True),
        ),
    ]
