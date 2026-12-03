from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [("clients", "0001_initial")]
    operations = [
        migrations.RenameField(
            model_name="client", old_name="activating_time", new_name="join_time"
        )
    ]
