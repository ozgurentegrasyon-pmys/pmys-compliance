import json
from hashlib import sha256

from django.contrib.auth.decorators import login_required
from django.http import HttpResponse, JsonResponse
from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST

from ..models import Notification


def recent_notifications():
    return Notification.objects.order_by("-created_at", "-pk")[:100]


@login_required
@never_cache
@require_GET
def notifications_page(request):
    notifications = list(recent_notifications())
    state = json.dumps(
        [
            (item.pk, item.viewed, item.message, item.created_at.isoformat())
            for item in notifications
        ],
        ensure_ascii=False,
        separators=(",", ":"),
    )
    revision = sha256(state.encode()).hexdigest()[:20]
    if request.GET.get("revision") == revision:
        return HttpResponse(status=204)
    for item in notifications:
        text = item.message.casefold().replace("i\u0307", "i").replace("ı", "i")
        if "kritik" in text or "bütünlük değeri değişti" in text:
            item.severity = "critical"
        elif "uyari" in text or "başarisiz" in text:
            item.severity = "warning"
        else:
            item.severity = "info"
    template = "notification-items.html" if "revision" in request.GET else "notifications-page.html"
    return render(
        request,
        template,
        {
            "revision": revision,
            "notifications": notifications,
            "unread_count": sum(1 for item in notifications if not item.viewed),
            "through": max((item.pk for item in notifications), default=0),
        },
    )


@login_required
@never_cache
@require_GET
def notifications_list(request):
    data = [
        {
            "id": item.pk,
            "message": item.message,
            "viewed": item.viewed,
            "created_at": timezone.localtime(item.created_at).strftime("%d/%m/%Y %H:%M"),
        }
        for item in recent_notifications()
    ]
    return JsonResponse(data, safe=False)


@login_required
@never_cache
@require_POST
def mark_viewed(request, notif_id):
    items = Notification.objects.all()
    if notif_id >= 2**63:
        return JsonResponse({"success": False, "error": "Geçersiz bildirim."}, status=400)
    if notif_id:
        if not items.filter(pk=notif_id).update(viewed=True):
            return JsonResponse({"success": False, "error": "Bildirim bulunamadı."}, status=404)
    else:
        if "through" in request.POST:
            try:
                through = int(request.POST["through"])
                if not 0 < through < 2**63:
                    raise ValueError
            except ValueError:
                return JsonResponse({"success": False, "error": "Geçersiz bildirim."}, status=400)
            items = items.filter(pk__lte=through)
        items.filter(viewed=False).update(viewed=True)
    return JsonResponse({"success": True})
