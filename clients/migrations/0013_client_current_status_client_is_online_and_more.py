from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("clients", "0012_violation_method_violation_risk_level_and_more")]
    operations = [
        migrations.AddField(
            model_name="client",
            name="current_status",
            field=models.CharField(default="Idle", max_length=100),
        ),
        migrations.AddField(
            model_name="client", name="is_online", field=models.BooleanField(default=False)
        ),
        migrations.AddField(
            model_name="client",
            name="last_request_time",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="client",
            name="scan_path",
            field=models.CharField(default="Desktop", max_length=255),
        ),
    ]
