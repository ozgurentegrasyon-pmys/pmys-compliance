from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("clients", "0010_remove_scan_client_id_client_ip_address_and_more")]
    operations = [
        migrations.AddField(
            model_name="violation",
            name="raw_response",
            field=models.TextField(blank=True, null=True),
        )
    ]
