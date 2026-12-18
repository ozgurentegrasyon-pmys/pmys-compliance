from ipaddress import ip_address
from math import isfinite
from uuid import UUID
from django.db import transaction
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST
from clients.models import (
    Client,
    IntegrityViolation,
    Violation,
    Notification,
    SystemLog,
)
from .common import body
from .models import TaskReceipt
from clients.views.reports import category_filter
from .transport import QUEUE_ERRORS, scan_options, send_message


def update_integrity(client, master_hash):
    if not master_hash:
        return
    current = IntegrityViolation.objects.filter(client=client).order_by("-id").first()
    if current is None:
        IntegrityViolation.objects.create(
            client=client, new_hash=master_hash, is_resolved=True
        )
    elif current.new_hash != master_hash:
        IntegrityViolation.objects.create(client=client, new_hash=master_hash)
        Notification.objects.create(
            message=f"{client.display_name} ajanının bütünlük değeri değişti."
        )


@require_POST
def heartbeat(request):
    try:
        data = body(request)
        device_id = UUID(str(data["device_id"]))
        inventory = data.get("inventory", {})
        telemetry = data.get("telemetry", {})
        if not isinstance(inventory, dict) or not isinstance(telemetry, dict):
            raise ValueError
        mac = inventory.get("mac_address") or ""
        digest = telemetry.get("integrity_hash") or ""
        if (
            not isinstance(mac, str)
            or len(mac) > 100
            or not isinstance(digest, str)
            or len(digest) > 128
        ):
            raise ValueError
        mac = mac.strip().lower()
        users = inventory.get("users", [])
        changed = telemetry.get("changed_files", [])
        if (
            not isinstance(users, list)
            or not isinstance(changed, list)
            or not all(
                isinstance(path, str) and path.startswith("/") and "\x00" not in path
                for path in changed
            )
        ):
            raise ValueError
        changed = list(dict.fromkeys(changed))[:100]
        with transaction.atomic():
            client = (
                Client.objects.select_for_update()
                .filter(pmys_device_id=device_id)
                .first()
            )
            if not client and mac:
                client = (
                    Client.objects.select_for_update()
                    .filter(mac_address__iexact=mac, pmys_device_id__isnull=True)
                    .first()
                )
            if not client:
                client = Client(
                    client_id=str(device_id),
                    pmys_device_id=device_id,
                    join_time=timezone.now(),
                )
            client.pmys_device_id = device_id
            if "ip_address" in inventory:
                ip = inventory["ip_address"]
                client.ip_address = str(ip_address(str(ip))) if ip else None
            if mac:
                client.mac_address = mac
            if "users" in inventory:
                client.username = ", ".join(str(user) for user in users)[:150]
            if inventory.get("hostname"):
                client.hostname = str(inventory["hostname"])[:255]
            if (
                telemetry.get("settings")
                and not client.settings_task_id
                and not client.settings_status
            ):
                apply_settings(client, telemetry["settings"])
            client.last_request_time = timezone.now()
            client.save()
            update_integrity(client, digest)
            if (
                client.is_active
                and changed
                and not client.active_task_id
                and client.settings_status != "pending"
            ):
                try:
                    send_message(
                        client.client_id,
                        {
                            "type": "start-scan",
                            "files": changed,
                            "scan_mode": client.scan_type,
                            "module_code": client.module_code,
                        },
                    )
                except QUEUE_ERRORS:
                    SystemLog.objects.create(
                        level="WARNING",
                        message=f"{client.display_name} için değişen dosyalar tarama sırasına alınamadı.",
                    )
        return JsonResponse({"ok": True})
    except (KeyError, ValueError, TypeError):
        return JsonResponse({"error": "Invalid heartbeat"}, status=400)


def apply_settings(client, payload):
    if not isinstance(payload, dict) or not isinstance(payload.get("is_active"), bool):
        raise ValueError
    mode, code = scan_options(payload["scan_mode"], payload["module_code"])
    client.scan_type = mode
    client.module_code = code
    client.is_active = payload["is_active"]
    client.scan_mode = {1: "KVKK", 2: "REKABET", 3: "KVKK + REKABET"}[code]


def apply_scan(client, payload):
    mode, module_code = scan_options(
        payload.get("scan_mode", "basic"), payload.get("module_code", 1)
    )
    files = payload.get("files", [])
    errors = payload.get("errors", [])
    if not isinstance(files, list) or not isinstance(errors, list):
        raise ValueError
    categories = (
        ["with_kvkk", "with_rekabet"]
        if module_code == 3
        else ["with_kvkk" if module_code == 1 else "with_rekabet"]
    )
    total = 0
    unique = {entry["file_path"]: entry for entry in files}
    for path, entry in unique.items():
        if not isinstance(path, str) or not path.strip() or "\x00" in path:
            raise ValueError
        deleted = entry.get("deleted", False)
        results = entry.get("results", [] if deleted else None)
        if (
            not isinstance(deleted, bool)
            or not isinstance(results, list)
            or (deleted and results)
        ):
            raise ValueError
        old = Violation.objects.filter(client=client, file_path=path)
        if not deleted and module_code != 3:
            old = old.filter(category_filter("kvkk" if module_code == 1 else "rekabet"))
        old.delete()
        for issue in results:
            if not isinstance(issue, dict):
                raise ValueError
            score = float(issue.get("score", 0))
            if not isfinite(score):
                raise ValueError
            if issue.get("method") == "BASIC_SCAN" and score <= 1:
                score *= 100
            law = issue.get("model_kanun_adi", categories[0])
            if law not in categories:
                raise ValueError("Result belongs to a different module")
            Violation.objects.create(
                client=client,
                file_path=path,
                scan_mode=mode,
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
    client.current_status = (
        "Cancelled" if payload.get("cancelled") else "Partial" if errors else "Idle"
    )
    client.scan_start_time = None
    client.active_task_id = ""
    client.save()
    if total:
        Notification.objects.create(
            message=f"{client.display_name} taramasında {total} bulgu kaydedildi."
        )
    if payload.get("errors"):
        SystemLog.objects.create(
            level="WARNING",
            message=f"{client.display_name} taramasında {len(payload['errors'])} dosya işlenemedi.",
        )


@require_POST
def result(request):
    try:
        data = body(request)
        device_id = UUID(str(data["device_id"]))
        task_id = data["task_id"]
        payload = data.get("result", {})
        action = data.get("action")
        status = data.get("status")
        if (
            not isinstance(task_id, str)
            or not task_id.strip()
            or len(task_id) > 128
            or not isinstance(payload, dict)
            or action not in ("start-scan", "update-settings")
            or not isinstance(data.get("success"), bool)
            or not isinstance(payload.get("cancelled", False), bool)
            or status not in (None, "succeeded", "failed", "cancelled")
            or (status is not None and (status == "succeeded") != data["success"])
            or (data["success"] and payload.get("cancelled"))
        ):
            raise ValueError
        with transaction.atomic():
            receipt, created = TaskReceipt.objects.get_or_create(
                task_id=task_id, defaults={"device_id": device_id}
            )
            if not created:
                if receipt.device_id != device_id:
                    raise ValueError
                return JsonResponse({"ok": True, "duplicate": True})
            client = Client.objects.select_for_update().get(pmys_device_id=device_id)
            if (action == "start-scan" and client.settings_task_id == task_id) or (
                action == "update-settings" and client.active_task_id == task_id
            ):
                raise ValueError
            if (
                action == "start-scan"
                and client.active_task_id
                and client.active_task_id != task_id
            ):
                return JsonResponse({"ok": True, "superseded": True})
            if action == "update-settings":
                if client.settings_task_id and client.settings_task_id != task_id:
                    return JsonResponse({"ok": True, "superseded": True})
                if status == "cancelled" or payload.get("cancelled"):
                    client.settings_status = "cancelled"
                elif data["success"]:
                    apply_settings(client, payload)
                    client.settings_status = "applied"
                else:
                    client.settings_status = "failed"
                client.save(
                    update_fields=[
                        "scan_type",
                        "module_code",
                        "is_active",
                        "scan_mode",
                        "settings_status",
                    ]
                )
                SystemLog.objects.create(
                    level="WARNING" if client.settings_status == "failed" else "INFO",
                    message=f"{client.display_name}: {client.settings_feedback}",
                )
            elif action == "start-scan":
                cancelled = status == "cancelled" or bool(payload.get("cancelled"))
                if (
                    status is None
                    and not data.get("success")
                    and client.current_status == "Cancelled"
                ):
                    cancelled = True
                if cancelled:
                    apply_scan(client, {**payload, "cancelled": True})
                elif data.get("success"):
                    apply_scan(client, payload)
                else:
                    client.current_status = "Failed"
                    client.active_task_id = ""
                    client.scan_start_time = None
                    client.save(
                        update_fields=[
                            "current_status",
                            "active_task_id",
                            "scan_start_time",
                        ]
                    )
                    reason = str(
                        data.get("error")
                        or payload.get("error")
                        or "Ajan hata bildirdi."
                    )[:1000]
                    SystemLog.objects.create(
                        level="WARNING",
                        message=f"{client.display_name} taraması tamamlanamadı. {reason}",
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
