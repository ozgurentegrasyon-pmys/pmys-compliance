from uuid import UUID
from django.db import transaction
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST
from clients.models import Client, IntegrityViolation, Violation, Notification, SystemLog
from .common import body
from .models import TaskReceipt
from .transport import send_message


def update_integrity(client, master_hash):
    if not master_hash:
        return
    current = IntegrityViolation.objects.filter(client=client).order_by("-id").first()
    if current is None:
        IntegrityViolation.objects.create(client=client, new_hash=master_hash, is_resolved=True)
    elif current.new_hash != master_hash:
        current.new_hash = master_hash
        current.is_resolved = False
        current.detected_at = timezone.now()
        current.save()
        Notification.objects.create(message=f"{client.client_id} ajanının bütünlük değeri değişti.")


@require_POST
def heartbeat(request):
    try:
        data = body(request)
        device_id = UUID(data["device_id"])
        inventory = data.get("inventory", {})
        telemetry = data.get("telemetry", {})
        mac = str(inventory.get("mac_address", "")).lower()
        with transaction.atomic():
            client = Client.objects.select_for_update().filter(pmys_device_id=device_id).first()
            if not client and mac:
                client = (
                    Client.objects.select_for_update()
                    .filter(mac_address__iexact=mac, pmys_device_id__isnull=True)
                    .first()
                )
            if not client:
                client = Client(
                    client_id=str(device_id), pmys_device_id=device_id, join_time=timezone.now()
                )
            client.pmys_device_id = device_id
            client.ip_address = inventory.get("ip_address") or None
            client.mac_address = mac
            client.username = ", ".join(str(user) for user in inventory.get("users", []))[:150]
            if inventory.get("hostname"):
                client.hostname = str(inventory["hostname"])[:255]
            client.last_request_time = timezone.now()
            client.save()
            update_integrity(client, telemetry.get("integrity_hash"))
            changed = telemetry.get("changed_files", [])
            if client.is_active and changed and not client.active_task_id:
                send_message(
                    client.client_id,
                    {
                        "type": "start-scan",
                        "files": changed[:100],
                        "scan_mode": client.scan_type,
                        "module_code": client.module_code,
                    },
                )
        return JsonResponse({"ok": True})
    except (KeyError, ValueError, TypeError):
        return JsonResponse({"error": "Invalid heartbeat"}, status=400)


def apply_scan(client, payload):
    module_code = int(payload.get("module_code", 1))
    if module_code not in (1, 2, 3):
        raise ValueError("Invalid module code")
    categories = (
        ["with_kvkk", "with_rekabet"]
        if module_code == 3
        else ["with_kvkk" if module_code == 1 else "with_rekabet"]
    )
    total = 0
    for entry in payload.get("files", []):
        path = entry["file_path"]
        old = Violation.objects.filter(client=client, file_path=path)
        if not entry.get("deleted"):
            old = old.filter(law_category__in=categories)
        old.delete()
        for issue in entry.get("results", []):
            score = float(issue.get("score", 0))
            if issue.get("method") == "BASIC_SCAN" and score <= 1:
                score *= 100
            law = issue.get("model_kanun_adi", categories[0])
            if law not in categories:
                raise ValueError("Result belongs to a different module")
            Violation.objects.create(
                client=client,
                file_path=path,
                scan_mode=payload.get("scan_mode", "basic"),
                method=issue.get("method", "AI_ANALYSIS"),
                pii_type=issue.get("entity", "RISK_FOUND"),
                explanation=issue.get("description") or issue.get("explanation", ""),
                risk_level=issue.get("risk_level", "BELİRSİZ"),
                risk_score=max(0, min(100, score)),
                module_code=1 if law == "with_kvkk" else 2,
                law_category=law,
            )
            total += 1
    if not payload.get("cancelled"):
        client.last_scan = timezone.now()
    client.current_status = "Cancelled" if payload.get("cancelled") else "Idle"
    client.scan_start_time = None
    client.active_task_id = ""
    client.save()
    if total:
        Notification.objects.create(
            message=f"{client.client_id} taramasında {total} bulgu kaydedildi."
        )
    if payload.get("errors"):
        SystemLog.objects.create(
            level="WARNING",
            message=f"{client.client_id} taramasında {len(payload['errors'])} dosya işlenemedi.",
        )


@require_POST
def result(request):
    try:
        data = body(request)
        device_id = UUID(data["device_id"])
        task_id = str(data["task_id"])
        with transaction.atomic():
            _, created = TaskReceipt.objects.get_or_create(
                task_id=task_id, defaults={"device_id": device_id}
            )
            if not created:
                return JsonResponse({"ok": True, "duplicate": True})
            client = Client.objects.select_for_update().get(pmys_device_id=device_id)
            payload = data.get("result", {})
            action = data.get("action")
            if action == "start-scan" and client.active_task_id and client.active_task_id != task_id:
                return JsonResponse({"ok": True, "superseded": True})
            if action == "update-settings":
                if client.settings_task_id and client.settings_task_id != task_id:
                    return JsonResponse({"ok": True, "superseded": True})
                if data.get("success"):
                    mode = payload["scan_mode"]
                    code = int(payload["module_code"])
                    active = payload["is_active"]
                    if mode not in ("basic", "advanced", "hybrid") or code not in (1, 2, 3) or not isinstance(active, bool):
                        raise ValueError("Invalid settings result")
                    client.scan_type = mode
                    client.module_code = code
                    client.is_active = active
                    client.scan_mode = {1: "KVKK", 2: "REKABET", 3: "KVKK + REKABET"}[code]
                    client.settings_status = "applied"
                else:
                    client.settings_status = "failed"
                client.save(update_fields=["scan_type", "module_code", "is_active", "scan_mode", "settings_status"])
                SystemLog.objects.create(
                    level="INFO" if data.get("success") else "WARNING",
                    message=f"{client.display_name}: {client.settings_feedback}",
                )
            elif action == "start-scan":
                status = data.get("status")
                cancelled = status == "cancelled" or bool(payload.get("cancelled"))
                if status is None and not data.get("success") and client.current_status == "Cancelled":
                    cancelled = True
                if cancelled:
                    apply_scan(client, {**payload, "cancelled": True})
                elif data.get("success"):
                    apply_scan(client, payload)
                else:
                    client.current_status = "Failed"
                    client.active_task_id = ""
                    client.scan_start_time = None
                    client.save(update_fields=["current_status", "active_task_id", "scan_start_time"])
                    SystemLog.objects.create(
                        level="WARNING",
                        message=f"{client.client_id} görevi tamamlanamadı: {str(data.get('error', ''))[:1000]}",
                    )
        return JsonResponse({"ok": True})
    except (KeyError, ValueError, TypeError, Client.DoesNotExist):
        return JsonResponse({"error": "Invalid task result"}, status=400)


@require_GET
def summary(request):
    return JsonResponse(
        {
            "module": "compliance",
            "devices": Client.objects.count(),
            "connected": Client.objects.filter(
                last_request_time__gt=Client.online_cutoff()
            ).count(),
            "findings": Violation.objects.count(),
            "integrity": IntegrityViolation.objects.filter(is_resolved=False).count(),
        }
    )
