import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("clients", "0009_alter_client_client_id_alter_client_scan_type_and_more")]
    operations = [
        migrations.RemoveField(model_name="scan", name="client_id"),
        migrations.AddField(
            model_name="client",
            name="ip_address",
            field=models.GenericIPAddressField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="client",
            name="mac_address",
            field=models.CharField(blank=True, max_length=100, null=True),
        ),
        migrations.AddField(
            model_name="client",
            name="username",
            field=models.CharField(blank=True, max_length=150, null=True),
        ),
        migrations.AddField(
            model_name="scan",
            name="client",
            field=models.ForeignKey(
                default=1,
                on_delete=django.db.models.deletion.CASCADE,
                related_name="scans",
                to="clients.client",
            ),
            preserve_default=False,
        ),
    ]
