from django.shortcuts import render, get_object_or_404
from django.http import JsonResponse
from django.contrib.auth.decorators import login_required
from django.views.decorators.cache import never_cache
from ..models import IntegrityViolation, Client, Notification, SystemLog
from django.db.models import Prefetch
import json


@login_required
@never_cache
def integrity_page(request):
    clients = Client.objects.prefetch_related(
        Prefetch(
            "integrity_violations",
            queryset=IntegrityViolation.objects.order_by("-detected_at"),
            to_attr="latest_violations",
        )
    ).all()
    total_clients = clients.count()
    issue_count = IntegrityViolation.objects.filter(is_resolved=False).count()
    context = {
        "clients": clients,
        "total_count": total_clients,
        "issue_count": issue_count,
        "module_type": "integrity",
    }
    return render(request, "reports-integrity.html", context)


@login_required
@never_cache
def resolve_integrity_api(request):
    if request.method == "POST":
        try:
            data = json.loads(request.body)
            violation_id = data.get("id")
            violation = get_object_or_404(IntegrityViolation, id=violation_id)
            violation.is_resolved = True
            violation.save()
            client_name = violation.client.username or violation.client.client_id
            ip = request.META.get("HTTP_X_FORWARDED_FOR", request.META.get("REMOTE_ADDR"))
            Notification.objects.create(
                message=f" Bütünlük Onaylandı: {client_name} üzerindeki dosya değişikliği yönetici tarafından güvenli işaretlendi."
            )
            SystemLog.objects.create(
                level="ACTION",
                message=f" Bütünlük Doğrulama: '{request.user.username}' kullanıcısı, '{client_name}' cihazındaki hash değişimini (ID:{violation_id}) onayladı.",
                user=request.user.username,
                ip_address=ip,
            )
            return JsonResponse(
                {
                    "success": True,
                    "message": f"{violation.client.username} için bütünlük doğrulandı.",
                }
            )
        except Exception as e:
            SystemLog.objects.create(
                level="CRITICAL",
                message=f" Bütünlük Onayı Hatası: {str(e)}",
                user=request.user.username,
            )
            return JsonResponse({"success": False, "message": str(e)}, status=400)
    return JsonResponse({"success": False, "message": "Geçersiz istek metodu"}, status=405)
