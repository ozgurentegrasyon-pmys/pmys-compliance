from django.db import migrations, models
from django.db.models import F, OuterRef, Subquery


def recover_completed_scans(apps, schema_editor):
    Client = apps.get_model("clients", "Client")
    Scan = apps.get_model("clients", "Scan")
    database = schema_editor.connection.alias
    completed = (
        Scan.objects.using(database)
        .filter(client_id=OuterRef("pk"), end_time__lte=OuterRef("last_scan"))
        .order_by("-end_time")
    )
    Client.objects.using(database).filter(
        last_scan__isnull=False, last_scan=F("scan_start_time")
    ).update(last_scan=Subquery(completed.values("end_time")[:1]))


class Migration(migrations.Migration):
    dependencies = [("clients", "0018_client_hostname")]
    operations = [
        migrations.AddField(
            model_name="client",
            name="settings_task_id",
            field=models.CharField(blank=True, default="", max_length=128),
        ),
        migrations.AddField(
            model_name="client",
            name="settings_status",
            field=models.CharField(blank=True, default="", max_length=12),
        ),
        migrations.RunPython(recover_completed_scans, migrations.RunPython.noop),
    ]
