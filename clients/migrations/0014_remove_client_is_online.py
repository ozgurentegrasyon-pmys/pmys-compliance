from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [("clients", "0013_client_current_status_client_is_online_and_more")]
    operations = [migrations.RemoveField(model_name="client", name="is_online")]
