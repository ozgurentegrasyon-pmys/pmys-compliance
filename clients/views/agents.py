from pathlib import PurePosixPath

from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.db.models import Case, Exists, OuterRef, Value, When
from django.http import JsonResponse
from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from pmys_integration.common import body
from pmys_integration.transport import QUEUE_ERRORS, scan_options, send_message
from ..models import Client, IntegrityViolation, Notification, SystemLog
from ..templatetags.agent_labels import agent_status
from .logs import get_client_ip


MODULES = {1: "KVKK", 2: "Rekabet Kanunu", 3: "KVKK ve Rekabet Kanunu"}
TARGETS = {"HOME", "ALL", "MASAUSTU", "BELGELER", "INDIRILENLER"}


def error(message, status):
    return JsonResponse({"success": False, "message": message}, status=status)


def client_key(data):
    key = data["client_id"]
    if not isinstance(key, str) or not key.strip() or len(key) > 255 or "\x00" in key:
        raise ValueError
    return key


def scan_path(value):
    if (
        not isinstance(value, str)
        or len(value) > 255
        or any(ord(ch) < 32 for ch in value)
    ):
        raise ValueError
    targets = list(dict.fromkeys(item.strip() for item in value.split(",")))
    for item in targets:
        path = PurePosixPath(item)
        if item not in TARGETS and (
            not path.is_absolute() or len(path.parts) < 2 or ".." in path.parts
        ):
            raise ValueError
    return ",".join(targets)


def queue_client_settings(request):
    try:
        data = body(request)
        client_id = client_key(data)
        active = data["is_active"]
        if isinstance(active, str):
            active = {"true": True, "false": False}[active.lower()]
        if not isinstance(active, bool):
            raise ValueError
        mode, code = scan_options(
            data.get("scan_type", "basic"), data.get("module_code", 1)
        )
    except (KeyError, ValueError):
        return error("Ajan ayarlarını kontrol edin.", 400)
    with transaction.atomic():
        client = Client.objects.select_for_update().filter(client_id=client_id).first()
        if not client:
            return error("Ajan bulunamadı.", 404)
        if not client.pmys_device_id:
            return error("Ajan merkeze kayıtlı değil.", 409)
        settings = {
            "client_id": client_id,
            "is_active": active,
            "scan_type": mode,
            "module_code": code,
        }
        try:
            task = send_message(
                client_id, {"type": "update-settings", "client": settings}
            )
        except QUEUE_ERRORS:
            return error(
                "Ayar isteği kuyruğa alınamadı. Ajanın onayladığı değerler korundu.",
                503,
            )
        client.settings_task_id = task["id"]
        client.settings_status = "pending"
        client.save(update_fields=["settings_task_id", "settings_status"])
        SystemLog.objects.create(
            level="ACTION",
            message=f"{client.display_name} için tarama ayarları sıraya alındı.",
            user=getattr(request, "pmys_username", request.user.username),
            ip_address=get_client_ip(request),
        )
    return JsonResponse(
        {"success": True, "message": client.settings_feedback}, status=202
    )


def client_states():
    history = IntegrityViolation.objects.filter(client_id=OuterRef("pk"))
    return Client.objects.annotate(
        integrity_status=Case(
            When(Exists(history.filter(is_resolved=False)), then=Value("fail")),
            When(Exists(history), then=Value("ok")),
            default=Value("none"),
        )
    )


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
def clients_page(request):
    if request.method == "POST":
        return queue_client_settings(request)
    clients = client_states().order_by("-join_time", "client_id")
    return render(request, "clients-page.html", {"clients": clients})


@login_required
@never_cache
@require_GET
def client_info(request, client_id):
    client = client_states().filter(pk=client_id).first()
    if not client:
        return error("Ajan bulunamadı.", 404)
    state = {field.name: getattr(client, field.name) for field in Client._meta.fields}
    state.update(
        status_label=agent_status(client.current_status),
        has_violation=client.integrity_status == "fail",
        integrity_status=client.integrity_status,
        display_name=client.display_name,
        settings_feedback=client.settings_feedback,
        is_online=client.is_online,
    )
    return JsonResponse({"success": True, "client": state})


def cancel_scan(client):
    if not client.active_task_id:
        return "Etkin tarama bulunmuyor."
    result = send_message(client.pk, {"type": "cancel-scan"})
    status = result.get("status")
    if status == "cancelled":
        client.current_status = "Cancelled"
        message = "Tarama iptal edildi."
    elif status == "running" and result.get("cancelled") is True:
        client.current_status = "Cancelling"
        message = "İptal isteği iletildi. Ajanın yanıtı bekleniyor."
    elif status in ("succeeded", "failed"):
        client.current_status = "Finishing"
        message = "Tarama sona erdi. Sonuç bekleniyor."
    else:
        raise ValueError
    client.save(update_fields=["current_status"])
    Notification.objects.create(message=f"{client.display_name}: {message}")
    return message


@login_required
@never_cache
@require_POST
def update_client_scan(request):
    try:
        data = body(request)
        client_id = client_key(data)
        action = data["action"]
        if action == "start":
            path = scan_path(data.get("path", "HOME"))
            mode, code = scan_options(
                data.get("scan_type", "basic"), data.get("module_code", 1)
            )
        elif action != "cancel":
            raise ValueError
    except (KeyError, ValueError):
        return error("Tarama işlemini, kapsamını ve hedef yolunu kontrol edin.", 400)
    try:
        with transaction.atomic():
            client = Client.objects.select_for_update().filter(pk=client_id).first()
            if not client:
                return error("Ajan bulunamadı.", 404)
            if action == "cancel":
                message = cancel_scan(client)
                if client.active_task_id:
                    SystemLog.objects.create(
                        level="ACTION",
                        message=f"{client.display_name}: {message}",
                        user=getattr(request, "pmys_username", request.user.username),
                        ip_address=get_client_ip(request),
                    )
            else:
                if client.active_task_id:
                    return error("Tarama zaten devam ediyor.", 400)
                if not client.pmys_device_id:
                    return error("Ajan merkeze kayıtlı değil.", 409)
                send_message(
                    client_id,
                    {
                        "type": "start-scan",
                        "client_id": client_id,
                        "path": path,
                        "scan_mode": mode,
                        "module_code": code,
                        "timestamp": timezone.now().isoformat(),
                    },
                )
                client.scan_path = path
                client.save(update_fields=["scan_path"])
                client.refresh_from_db()
                message = f"{client.display_name} için {MODULES[code]} taraması sıraya alındı."
                SystemLog.objects.create(
                    level="ACTION",
                    message=message,
                    user=getattr(request, "pmys_username", request.user.username),
                    ip_address=get_client_ip(request),
                )
                Notification.objects.create(message=message)
            state = {
                "active_task_id": client.active_task_id,
                "current_status": client.current_status,
                "status_label": agent_status(client.current_status),
                "scan_start_time": client.scan_start_time,
                "scan_path": client.scan_path,
            }
    except QUEUE_ERRORS:
        return error("Tarama isteği işlenemedi. Biraz sonra yeniden deneyin.", 503)
    return JsonResponse({"success": True, "message": message, "scan": state})


@login_required
@never_cache
@require_POST
@transaction.atomic
def delete_client(request, client_id):
    client = Client.objects.select_for_update().filter(pk=client_id).first()
    if not client:
        return error("Ajan bulunamadı.", 404)
    if client.active_task_id or client.settings_status == "pending":
        return error(
            "Süren tarama veya bekleyen ayar isteği tamamlanmadan ajan kaydı silinemez.",
            409,
        )
    message = f"{client.display_name} cihazının uyumluluk kaydı silindi."
    client.delete()
    SystemLog.objects.create(
        level="CRITICAL",
        message=message,
        user=getattr(request, "pmys_username", request.user.username),
        ip_address=get_client_ip(request),
    )
    Notification.objects.create(message=message)
    return JsonResponse({"success": True, "message": message})
