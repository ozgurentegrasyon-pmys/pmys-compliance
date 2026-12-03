from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("clients", "0003_alter_client_client_id_alter_client_join_time_and_more")]
    operations = [
        migrations.CreateModel(
            name="Notification",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                ("message", models.CharField()),
                ("created_at", models.DateTimeField(auto_now_add=True)),
            ],
        )
    ]
