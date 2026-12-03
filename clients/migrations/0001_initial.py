import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    initial = True
    dependencies = []
    operations = [
        migrations.CreateModel(
            name="Client",
            fields=[
                ("client_id", models.IntegerField(primary_key=True, serialize=False)),
                ("is_active", models.BooleanField(default=True)),
                ("last_scan", models.DateTimeField()),
                ("activating_time", models.DateField()),
            ],
        ),
        migrations.CreateModel(
            name="Scan",
            fields=[
                ("scan_id", models.IntegerField(primary_key=True, serialize=False)),
                ("start_time", models.DateTimeField()),
                ("end_time", models.DateTimeField()),
                ("process_time", models.IntegerField()),
                (
                    "client_id",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE, to="clients.client"
                    ),
                ),
            ],
        ),
    ]
