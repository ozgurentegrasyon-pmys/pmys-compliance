from django.db import models


class TaskReceipt(models.Model):
    task_id = models.CharField(max_length=128, unique=True)
    device_id = models.UUIDField()
    received_at = models.DateTimeField(auto_now_add=True)
