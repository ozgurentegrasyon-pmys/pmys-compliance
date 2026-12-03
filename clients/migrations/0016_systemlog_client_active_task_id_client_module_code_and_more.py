import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("clients", "0015_client_scan_start_time"),
    ]

    operations = [
        migrations.CreateModel(
            name="SystemLog",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                (
                    "level",
                    models.CharField(
                        choices=[
                            ("INFO", "Bilgi"),
                            ("WARNING", "Uyarı"),
                            ("CRITICAL", "Kritik"),
                            ("ACTION", "Kullanıcı İşlemi"),
                        ],
                        default="INFO",
                        max_length=10,
                    ),
                ),
                ("message", models.TextField()),
                ("user", models.CharField(blank=True, max_length=150, null=True)),
                ("ip_address", models.GenericIPAddressField(blank=True, null=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
            ],
            options={
                "ordering": ["-created_at"],
            },
        ),
        migrations.AddField(
            model_name="client",
            name="active_task_id",
            field=models.CharField(blank=True, default="", max_length=128),
        ),
        migrations.AddField(
            model_name="client",
            name="module_code",
            field=models.PositiveSmallIntegerField(default=1),
        ),
        migrations.AddField(
            model_name="client",
            name="pmys_device_id",
            field=models.UUIDField(blank=True, null=True, unique=True),
        ),
        migrations.AddField(
            model_name="client",
            name="scan_mode",
            field=models.CharField(default="kvkk", max_length=100),
        ),
        migrations.AddField(
            model_name="violation",
            name="law_category",
            field=models.CharField(blank=True, max_length=20, null=True),
        ),
        migrations.AddField(
            model_name="violation",
            name="module_code",
            field=models.IntegerField(default=1),
        ),
        migrations.AlterField(
            model_name="violation",
            name="risk_score",
            field=models.FloatField(default=0),
        ),
        migrations.CreateModel(
            name="IntegrityViolation",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                ("new_hash", models.CharField(max_length=128)),
                ("detected_at", models.DateTimeField(auto_now_add=True)),
                ("is_resolved", models.BooleanField(default=False)),
                (
                    "client",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="integrity_violations",
                        to="clients.client",
                    ),
                ),
            ],
            options={
                "ordering": ["-detected_at"],
            },
        ),
    ]
