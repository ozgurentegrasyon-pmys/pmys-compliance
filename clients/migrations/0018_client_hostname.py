from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("clients", "0017_normalize_risk_scores")]
    operations = [
        migrations.AddField(
            model_name="client",
            name="hostname",
            field=models.CharField(max_length=255, blank=True, default=""),
        ),
    ]
