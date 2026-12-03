from django.shortcuts import render
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from ..models import Notification
from django.contrib.auth.decorators import login_required
from django.views.decorators.cache import never_cache


@login_required
@never_cache
def notifications_page(request):
    notifs = Notification.objects.all().order_by("-created_at")
    context = {
        "notifications": notifs,
        "all_notifications_count": notifs.count(),
        "critical_count": notifs.filter(message__icontains="KRİTİK").count(),
        "warning_count": notifs.filter(message__icontains="UYARI").count(),
    }
    return render(request, "notifications-page.html", context)


@login_required
@never_cache
def notifications_list(request):
    notifs = Notification.objects.all().order_by("-created_at")[:100]
    data = [
        {
            "id": n.id,
            "message": n.message,
            "viewed": n.viewed,
            "created_at": n.created_at.strftime("%d/%m/%Y %H:%M"),
        }
        for n in notifs
    ]
    return JsonResponse(data, safe=False)


@csrf_exempt
def mark_viewed(request, notif_id):
    try:
        if notif_id == 0:
            Notification.objects.filter(viewed=False).update(viewed=True)
            return JsonResponse({"success": True, "message": "Hepsi okundu."})
        notif = Notification.objects.get(id=notif_id)
        notif.viewed = True
        notif.save()
        return JsonResponse({"success": True})
    except Notification.DoesNotExist:
        return JsonResponse({"success": False, "error": "Bildirim bulunamadı."}, status=404)
