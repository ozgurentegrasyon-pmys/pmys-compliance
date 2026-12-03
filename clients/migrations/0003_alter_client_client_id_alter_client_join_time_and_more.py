from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("clients", "0002_rename_activating_time_client_join_time")]
    operations = [
        migrations.AlterField(
            model_name="client",
            name="client_id",
            field=models.CharField(primary_key=True, serialize=False),
        ),
        migrations.AlterField(
            model_name="client", name="join_time", field=models.DateTimeField(null=True)
        ),
        migrations.AlterField(
            model_name="client", name="last_scan", field=models.DateTimeField(null=True)
        ),
    ]
