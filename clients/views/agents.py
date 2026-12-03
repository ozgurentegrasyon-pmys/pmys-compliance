import json
from django.shortcuts import render
from django.http import JsonResponse
from django.contrib.auth.decorators import login_required
from django.views.decorators.csrf import csrf_exempt
from django.utils import timezone
from django.db import transaction
from ..models import Client, IntegrityViolation, Notification, SystemLog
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


@login_required
@csrf_exempt
@never_cache
def update_client_settings(request):
    if request.method == "POST":
        try:
            data = json.loads(request.body)
            client = Client.objects.filter(client_id=data.get("client_id")).first()
            if client:
                old_mode = client.scan_mode
                module_code = int(data.get("module_code", 1))
                new_mode = get_module_text(module_code)
                is_active_val = data.get("is_active")
                client.is_active = (
                    str(is_active_val).lower() == "true"
                    if not isinstance(is_active_val, bool)
                    else is_active_val
                )
                client.scan_type = data.get("scan_type", "basic")
                module_code = int(data.get("module_code", 1))
                client.scan_mode = get_module_text(module_code)
                client.module_code = module_code
                client.save()
                SystemLog.objects.create(
                    level="ACTION",
                    message=f" Ayar Güncellendi: '{client.username}' cihazı için mod {old_mode} -> {new_mode} yapıldı.",
                    user=request.user.username,
                    ip_address=get_client_ip(request),
                )
                Notification.objects.create(
                    message=f" Ayar Güncellendi: {client.username} için mod {client.scan_mode} olarak değiştirildi."
                )
                message = {
                    "type": "update-settings",
                    "client": {
                        "is_active": client.is_active,
                        "scan_type": client.scan_type,
                        "scan_mode": client.scan_mode,
                        "module_code": module_code,
                    },
                }
                send_message(client_id=client.client_id, message=json.dumps(message))
                return JsonResponse({"success": True})
        except Exception as e:
            return JsonResponse({"success": False, "message": str(e)})
    return JsonResponse({"success": False}, status=400)


@login_required
@never_cache
def clients_page(request):
    if request.method == "POST":
        try:
            data = json.loads(request.body)
            client_id = data.get("client_id")
            client = Client.objects.filter(client_id=client_id).first()
            if not client:
                return JsonResponse({"success": False, "message": "Ajan bulunamadı"}, status=404)
            client.is_active = str(data.get("is_active")).lower() == "true"
            client.scan_type = data.get("scan_type")
            m_code = int(data.get("module_code", 1))
            client.scan_mode = get_module_text(m_code)
            client.module_code = m_code
            client.save()
            message = {
                "type": "update-settings",
                "client": {
                    "client_id": client.client_id,
                    "is_active": client.is_active,
                    "scan_type": client.scan_type,
                    "module_code": m_code,
                },
            }
            send_message(client_id=client_id, message=json.dumps(message))
            return JsonResponse({"success": True, "message": "Ajan güncellendi."})
        except Exception as e:
            return JsonResponse({"success": False, "message": str(e)}, status=400)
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
        client_data["has_violation"] = has_violation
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
            client = Client.objects.filter(client_id=client_id).first()
            if not client:
                return JsonResponse({"success": False, "message": "Ajan bulunamadı"}, status=404)
            with transaction.atomic():
                if action == "cancel":
                    Notification.objects.create(message=f" Tarama İptal Edildi: {client.username}")
                    message = {"type": "cancel-scan", "client_id": client_id}
                    client.current_status = "Idle"
                    client.scan_start_time = None
                    msg_text = "Tarama iptal isteği gönderildi."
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
                    client.current_status = "Scanning"
                    client.scan_path = path
                    client.scan_type = scan_type
                    client.scan_mode = mode_text
                    client.module_code = module_code
                    client.scan_start_time = start_now
                    client.last_scan = start_now
                    msg_text = f"Tarama başlatıldı: {mode_text}"
                client.save()
                send_message(client_id=client_id, message=json.dumps(message))
            return JsonResponse({"success": True, "message": msg_text})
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
