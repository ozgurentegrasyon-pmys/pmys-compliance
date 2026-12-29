from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer
from django.db import transaction
from django.db.models.signals import post_save
from django.dispatch import receiver
from django.utils import timezone

from .models import Notification


def publish_notification(notification_id):
    item = Notification.objects.filter(pk=notification_id).first()
    if not item:
        return
    async_to_sync(get_channel_layer().group_send)(
        "notifications",
        {
            "type": "notify",
            "id": item.id,
            "message": item.message,
            "viewed": item.viewed,
            "unread_count": Notification.objects.filter(viewed=False).count(),
            "created_at": timezone.localtime(item.created_at).strftime("%Y-%m-%d %H:%M:%S"),
        },
    )


@receiver(post_save, sender=Notification)
def send_notification(sender, instance, created, **kwargs):
    if created:
        latest = Notification.objects.order_by("-created_at", "-pk").values_list("pk", flat=True)[
            :100
        ]
        Notification.objects.exclude(pk__in=latest).delete()
        notification_id = instance.pk
        transaction.on_commit(lambda: publish_notification(notification_id), robust=True)
