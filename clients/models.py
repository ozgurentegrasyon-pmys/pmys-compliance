from django.db import models
from django.utils import timezone
import datetime


class Client(models.Model):
    pmys_device_id = models.UUIDField(null=True, blank=True, unique=True)
    active_task_id = models.CharField(max_length=128, blank=True, default="")
    settings_task_id = models.CharField(max_length=128, blank=True, default="")
    settings_status = models.CharField(max_length=12, blank=True, default="")
    module_code = models.PositiveSmallIntegerField(default=1)
    client_id = models.CharField(primary_key=True, max_length=255)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    mac_address = models.CharField(max_length=100, null=True, blank=True)
    username = models.CharField(max_length=150, null=True, blank=True)
    hostname = models.CharField(max_length=255, blank=True, default="")
    is_active = models.BooleanField(default=False)
    scan_type = models.CharField(default="basic", max_length=50)
    last_scan = models.DateTimeField(null=True)
    join_time = models.DateTimeField(null=True)
    current_status = models.CharField(max_length=100, default="Idle")
    last_request_time = models.DateTimeField(null=True, blank=True)
    scan_path = models.CharField(max_length=255, default="Desktop")
    scan_start_time = models.DateTimeField(null=True, blank=True)
    scan_mode = models.CharField(default="kvkk", max_length=100)

    @property
    def display_name(self):
        return self.hostname or self.username or self.client_id

    @staticmethod
    def online_cutoff(now=None):
        return (now or timezone.now()) - datetime.timedelta(seconds=90)

    @property
    def is_online(self):
        return self.last_request_time is not None and self.last_request_time > self.online_cutoff()

    @property
    def settings_feedback(self):
        return {
            "pending": "Ayarlar kuyrukta. Ajanın onayı bekleniyor.",
            "applied": "Ajan ayarları uyguladı.",
            "failed": "Ajan ayarları uygulayamadı. Yeniden deneyebilirsiniz.",
        }.get(self.settings_status, "")

    def __str__(self):
        return f"{self.client_id} ({self.username})"


class Scan(models.Model):
    scan_id = models.IntegerField(primary_key=True)
    client = models.ForeignKey(Client, on_delete=models.CASCADE, related_name="scans")
    start_time = models.DateTimeField()
    end_time = models.DateTimeField()
    process_time = models.IntegerField()


class Notification(models.Model):
    message = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)
    viewed = models.BooleanField(default=False)


class Violation(models.Model):
    client = models.ForeignKey(Client, on_delete=models.CASCADE, related_name="violations")
    file_path = models.TextField()
    scan_mode = models.CharField(max_length=50, null=True)
    method = models.CharField(max_length=50, null=True)
    pii_type = models.CharField(max_length=100)
    explanation = models.TextField(null=True, blank=True)
    risk_level = models.CharField(max_length=20, null=True)
    raw_response = models.TextField(null=True, blank=True)
    risk_score = models.FloatField(default=0)
    detected_at = models.DateTimeField(auto_now_add=True)
    module_code = models.IntegerField(default=1)
    law_category = models.CharField(max_length=20, null=True, blank=True)

    class Meta:
        ordering = ["-detected_at"]


class IntegrityViolation(models.Model):
    client = models.ForeignKey(
        Client, on_delete=models.CASCADE, related_name="integrity_violations"
    )
    new_hash = models.CharField(max_length=128)
    detected_at = models.DateTimeField(auto_now_add=True)
    is_resolved = models.BooleanField(default=False)

    class Meta:
        ordering = ["-detected_at"]

    def __str__(self):
        return f"Integrity Check: {self.client.client_id} at {self.detected_at}"


class SystemLog(models.Model):
    LOG_TYPES = (
        ("INFO", "Bilgi"),
        ("WARNING", "Uyarı"),
        ("CRITICAL", "Kritik"),
        ("ACTION", "Kullanıcı İşlemi"),
    )
    level = models.CharField(max_length=10, choices=LOG_TYPES, default="INFO")
    message = models.TextField()
    user = models.CharField(max_length=150, null=True, blank=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
