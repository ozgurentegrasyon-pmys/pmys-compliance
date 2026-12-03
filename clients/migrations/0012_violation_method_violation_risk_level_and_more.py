from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("clients", "0011_violation_raw_response")]
    operations = [
        migrations.AddField(
            model_name="violation", name="method", field=models.CharField(max_length=50, null=True)
        ),
        migrations.AddField(
            model_name="violation",
            name="risk_level",
            field=models.CharField(max_length=20, null=True),
        ),
        migrations.AddField(
            model_name="violation",
            name="scan_mode",
            field=models.CharField(max_length=50, null=True),
        ),
    ]
