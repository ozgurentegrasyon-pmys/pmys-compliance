from django.db.models.signals import post_save
from django.dispatch import receiver
from .models import Notification
import logging
from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer


@receiver(post_save, sender=Notification)
def send_notification(sender, instance, created, **kwargs):
    if created:
        max_records = 100
        ids_to_keep = Notification.objects.order_by("-created_at")[:max_records].values_list(
            "id", flat=True
        )
        Notification.objects.exclude(id__in=ids_to_keep).delete()
        unread_count = Notification.objects.filter(viewed=False).count()
        channel_layer = get_channel_layer()
        try:
            async_to_sync(channel_layer.group_send)(
                "notifications",
                {
                    "type": "notify",
                    "id": instance.id,
                    "message": instance.message,
                    "viewed": instance.viewed,
                    "unread_count": unread_count,
                    "created_at": instance.created_at.strftime("%Y-%m-%d %H:%M:%S"),
                },
            )
        except Exception:
            logging.getLogger(__name__).warning("Notification broadcast unavailable")
