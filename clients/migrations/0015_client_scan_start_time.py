from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("clients", "0014_remove_client_is_online")]
    operations = [
        migrations.AddField(
            model_name="client",
            name="scan_start_time",
            field=models.DateTimeField(blank=True, null=True),
        )
    ]
