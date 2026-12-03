from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("clients", "0004_notification")]
    operations = [
        migrations.AddField(
            model_name="notification", name="viewed", field=models.BooleanField(default=False)
        ),
        migrations.AlterField(model_name="notification", name="message", field=models.TextField()),
    ]
