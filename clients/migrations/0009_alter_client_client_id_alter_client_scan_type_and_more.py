import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("clients", "0008_alter_client_is_active")]
    operations = [
        migrations.AlterField(
            model_name="client",
            name="client_id",
            field=models.CharField(max_length=255, primary_key=True, serialize=False),
        ),
        migrations.AlterField(
            model_name="client",
            name="scan_type",
            field=models.CharField(default="basic", max_length=50),
        ),
        migrations.CreateModel(
            name="Violation",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                ("file_path", models.TextField()),
                ("pii_type", models.CharField(max_length=100)),
                ("explanation", models.TextField(blank=True, null=True)),
                ("risk_score", models.IntegerField(default=0)),
                ("detected_at", models.DateTimeField(auto_now_add=True)),
                (
                    "client",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="violations",
                        to="clients.client",
                    ),
                ),
            ],
            options={"ordering": ["-detected_at"]},
        ),
    ]
