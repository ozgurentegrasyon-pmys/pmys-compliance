import json

import requests
from django.shortcuts import render
from django.http import JsonResponse
from django.contrib.auth.decorators import login_required
from django.views.decorators.csrf import csrf_exempt
from django.utils import timezone
from django.db import transaction
from ..models import Client, IntegrityViolation, Notification, SystemLog
from ..templatetags.agent_labels import agent_status
from pmys_integration.transport import send_message
from django.views.decorators.cache import never_cache


def get_client_ip(request):
    x_forwarded_for = request.META.get("HTTP_X_FORWARDED_FOR")
    if x_forwarded_for:
        return x_forwarded_for.split(",")[0]
    return request.META.get("REMOTE_ADDR")


def get_module_text(code):
    code = int(code)
    if code == 3:
        return "KVKK + REKABET"
    if code == 2:
        return "REKABET"
    return "KVKK"


def queue_client_settings(request):
    try:
        data = json.loads(request.body)
        if not isinstance(data, dict):
            raise ValueError
        active = data["is_active"]
        if isinstance(active, str):
            active = {"true": True, "false": False}[active.lower()]
        mode = data.get("scan_type", "basic")
        code = int(data.get("module_code", 1))
        if not isinstance(active, bool) or mode not in ("basic", "advanced", "hybrid") or code not in (1, 2, 3):
            raise ValueError
        client_id = data["client_id"]
    except (KeyError, ValueError, TypeError):
        return JsonResponse({"success": False, "message": "Ajan ayarlarını kontrol edin."}, status=400)
    with transaction.atomic():
        client = Client.objects.select_for_update().filter(client_id=client_id).first()
        if not client:
            return JsonResponse({"success": False, "message": "Ajan bulunamadı."}, status=404)
        if not client.pmys_device_id:
            return JsonResponse({"success": False, "message": "Ajan merkeze kayıtlı değil."}, status=409)
        settings = {"client_id": client_id, "is_active": active, "scan_type": mode, "module_code": code}
        try:
            task = send_message(client_id, {"type": "update-settings", "client": settings})
        except (ValueError, ConnectionError, TimeoutError, requests.RequestException):
            return JsonResponse(
                {"success": False, "message": "Ayar isteği kuyruğa alınamadı. Ajanın onayladığı değerler korundu."},
                status=503,
            )
        client.settings_task_id = str(task["id"])
        client.settings_status = "pending"
        client.save(update_fields=["settings_task_id", "settings_status"])
    return JsonResponse({"success": True, "message": client.settings_feedback}, status=202)


@login_required
@csrf_exempt
@never_cache
def update_client_settings(request):
    if request.method == "POST":
        return queue_client_settings(request)
    return JsonResponse({"success": False}, status=405)


@login_required
@never_cache
def clients_page(request):
    if request.method == "POST":
        return queue_client_settings(request)
    clients = Client.objects.all().order_by("-join_time")
    for client in clients:
        violations = IntegrityViolation.objects.filter(client_id=client.client_id)
        if not violations.exists():
            client.integrity_status = "none"
        elif violations.filter(is_resolved=False).exists():
            client.integrity_status = "fail"
        else:
            client.integrity_status = "ok"
    return render(request, "clients-page.html", {"clients": clients})


@login_required
@csrf_exempt
@never_cache
def client_info(request, client_id):
    client_data = Client.objects.filter(client_id=client_id).values().first()
    if client_data:
        has_violation = IntegrityViolation.objects.filter(
            client_id=client_id, is_resolved=False
        ).exists()
        client_data["status_label"] = agent_status(client_data["current_status"])
        client_data["has_violation"] = has_violation
        client_data["settings_feedback"] = Client(settings_status=client_data["settings_status"]).settings_feedback
        return JsonResponse({"success": True, "client": client_data})
    return JsonResponse({"success": False}, status=404)


@login_required
@csrf_exempt
@never_cache
def update_client_scan(request):
    if request.method == "POST":
        try:
            data = json.loads(request.body)
            client_id = data.get("client_id")
            action = data.get("action")
            with transaction.atomic():
                client = Client.objects.select_for_update().filter(client_id=client_id).first()
                if not client:
                    return JsonResponse({"success": False, "message": "Ajan bulunamadı"}, status=404)
                if action == "cancel":
                    if not client.active_task_id:
                        msg_text = "Etkin tarama bulunmuyor."
                    else:
                        result = send_message(client_id, {"type": "cancel-scan"})
                        status = result["status"]
                        if status == "cancelled":
                            client.current_status = "Cancelled"
                            msg_text = "Tarama iptal edildi."
                        elif status == "running" and result.get("cancelled"):
                            client.current_status = "Cancelling"
                            msg_text = "İptal isteği iletildi. Ajanın yanıtı bekleniyor."
                        elif status in {"succeeded", "failed"}:
                            client.current_status = "Finishing"
                            msg_text = "Tarama sona erdi. Sonuç bekleniyor."
                        else:
                            raise ValueError("Görev durumu doğrulanamadı.")
                        client.save(update_fields=["current_status"])
                        Notification.objects.create(message=f"{client.display_name}: {msg_text}")
                else:
                    if client.active_task_id:
                        return JsonResponse(
                            {"success": False, "message": "Tarama zaten devam ediyor."}, status=400
                        )
                    path = data.get("path", "HOME")
                    scan_type = data.get("scan_type", "basic").lower()
                    module_code = int(data.get("module_code", 1))
                    mode_text = get_module_text(module_code)
                    SystemLog.objects.create(
                        level="ACTION",
                        message=f" Tarama Başlatıldı: '{client.username}' üzerinde '{mode_text}' denetimi başlatıldı.",
                        user=request.user.username,
                        ip_address=get_client_ip(request),
                    )
                    Notification.objects.create(
                        message=f" Tarama Başlatıldı: {client.username} üzerinde {mode_text} taraması başladı."
                    )
                    start_now = timezone.now()
                    message = {
                        "type": "start-scan",
                        "client_id": client_id,
                        "path": path,
                        "scan_mode": scan_type,
                        "module_code": module_code,
                        "timestamp": start_now.strftime("%Y-%m-%d %H:%M:%S"),
                    }
                    client.scan_path = path
                    client.save(update_fields=["scan_path"])
                    send_message(client_id, message)
                    client.refresh_from_db()
                    msg_text = f"Tarama başlatıldı: {mode_text}"
                state = {
                    "active_task_id": client.active_task_id,
                    "current_status": client.current_status,
                    "status_label": agent_status(client.current_status),
                    "scan_start_time": client.scan_start_time,
                }
            return JsonResponse({"success": True, "message": msg_text, "scan": state})
        except Exception as e:
            return JsonResponse({"success": False, "message": str(e)}, status=400)


@login_required
@csrf_exempt
@never_cache
def delete_client(request, client_id):
    if request.method == "POST":
        client = Client.objects.filter(client_id=client_id).first()
        if client:
            c_name = client.username if client.username else client.client_id
            SystemLog.objects.create(
                level="CRITICAL",
                message=f" Ajan Silindi: '{c_name}' (ID: {client_id}) kalıcı olarak sistemden kaldırıldı.",
                user=request.user.username,
                ip_address=get_client_ip(request),
            )
            client.delete()
            Notification.objects.create(message=f" Ajan Silindi: {c_name} sistemden kaldırıldı.")
            return JsonResponse({"success": True, "message": "Ajan silindi."})
        return JsonResponse({"success": False, "message": "Ajan bulunamadı."}, status=404)
