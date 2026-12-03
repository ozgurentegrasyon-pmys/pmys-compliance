from django.db import migrations


def normalize(apps, schema_editor):
    violation = apps.get_model("clients", "Violation")
    for item in violation.objects.all().iterator():
        score = item.risk_score or 0
        if item.method == "BASIC_SCAN":
            score = score * 100 if 0 < score <= 1 else score
        elif item.method == "AI_ANALYSIS":
            score = 100 - score
        item.risk_score = max(0, min(100, score))
        item.save(update_fields=["risk_score"])


class Migration(migrations.Migration):
    dependencies = [("clients", "0016_systemlog_client_active_task_id_client_module_code_and_more")]
    operations = [migrations.RunPython(normalize, migrations.RunPython.noop)]
