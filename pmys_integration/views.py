import json
from hashlib import sha256
from ipaddress import ip_address
from math import isfinite
from pathlib import PurePosixPath
from re import fullmatch, sub
from uuid import UUID
from django.db import IntegrityError, transaction
from django.db.models import Q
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
from .transport import QUEUE_ERRORS, scan_options, send_message, task_owners


def checked_text(value, limit=None):
    if not isinstance(value, str) or "\x00" in value or (limit and len(value) > limit):
        raise ValueError
    return value


def optional_text(value, limit=None):
    return "" if value is None else checked_text(value, limit)


def normalized_hash(value):
    return value.lower() if fullmatch(r"[0-9a-fA-F]{64}", value) else value


def update_integrity(client, master_hash):
    if not master_hash:
        return
    master_hash = normalized_hash(master_hash)
    current = IntegrityViolation.objects.filter(client=client).order_by("-id").first()
    if current is None:
        IntegrityViolation.objects.create(client=client, new_hash=master_hash, is_resolved=True)
    elif normalized_hash(current.new_hash) != master_hash:
        IntegrityViolation.objects.create(client=client, new_hash=master_hash)
        Notification.objects.create(
            message=f"{client.display_name} ajanının bütünlük değeri değişti."
        )


def update_progress(client, telemetry):
    if (
        not client.active_task_id
        or client.current_status != "Scanning"
        or not client.scan_start_time
    ):
        return
    progress = telemetry.get("scan_progress")
    if (
        not isinstance(progress, dict)
        or progress.get("timestamp") != client.scan_start_time.isoformat()
    ):
        return
    stages = {
        "preparing": "Tarama hazırlanıyor.",
        "searching": "Dosyalar aranıyor.",
        "reading": "Dosya inceleniyor.",
        "kvkk": "KVKK modeli çalışıyor.",
        "rekabet": "Rekabet modeli çalışıyor.",
    }
    processed = progress.get("processed")
    errors = progress.get("errors")
    stage = progress.get("stage")
    if not isinstance(stage, str) or stage not in stages:
        return
    if not all(type(n) is int and 0 <= n < 2**31 for n in (processed, errors)):
        return
    parts = [stages[stage]]
    if processed:
        parts.append(f"{processed} dosya incelendi.")
    if errors:
        parts.append(f"{errors} hata oluştu.")
    client.scan_progress = " ".join(parts)


def ready_for_changes(client, telemetry):
    if telemetry.get("status", "Idle") != "Idle":
        return False
    if "settings" not in telemetry:
        return True
    reported = telemetry["settings"]
    if not isinstance(reported, dict) or reported.get("is_active") is not True:
        return False
    try:
        options = scan_options(reported.get("scan_mode"), reported.get("module_code"))
    except ValueError:
        return False
    return options == (client.scan_type, client.module_code)


def mac_forms(value):
    if not fullmatch(
        r"[0-9a-f]{12}|[0-9a-f]{2}([:-])(?:[0-9a-f]{2}\1){4}[0-9a-f]{2}|[0-9a-f]{4}(?:\.[0-9a-f]{4}){2}",
        value,
    ):
        return ()
    digits = sub(r"[:.-]", "", value)
    if digits == "0" * 12 or int(digits[:2], 16) & 1:
        return ()
    pairs = [digits[i : i + 2] for i in range(0, 12, 2)]
    dotted = ".".join(digits[i : i + 4] for i in range(0, 12, 4))
    return ":".join(pairs), "-".join(pairs), dotted, digits


def legacy_client(forms):
    match = Q()
    for address in forms:
        match |= Q(mac_address__iexact=address)
    candidates = list(Client.objects.select_for_update().filter(match).order_by("pk")[:2])
    if len(candidates) == 1 and candidates[0].pmys_device_id is None:
        return candidates[0]
    return None


@require_POST
def heartbeat(request):
    try:
        data = body(request)
        device_id = UUID(str(data["device_id"]))
        inventory = data.get("inventory", {})
        telemetry = data.get("telemetry", {})
        if not isinstance(inventory, dict) or not isinstance(telemetry, dict):
            raise ValueError
        mac = optional_text(inventory.get("mac_address"), 100).strip().lower()
        digest = optional_text(telemetry.get("integrity_hash"), 128).strip()
        hostname = optional_text(inventory.get("hostname")).strip()
        ip = optional_text(inventory.get("ip_address"))
        users = inventory.get("users", [])
        changed = telemetry.get("changed_files", [])
        if (
            not isinstance(users, list)
            or not all(checked_text(user).strip() for user in users)
            or not isinstance(changed, list)
            or not all(
                checked_text(path).startswith("/")
                and not path.startswith("//")
                and ".." not in PurePosixPath(path).parts
                for path in changed
            )
        ):
            raise ValueError
        changed = list(dict.fromkeys(changed))[:100]
        with transaction.atomic():
            client = Client.objects.select_for_update().filter(pmys_device_id=device_id).first()
            forms = mac_forms(mac)
            if not client and forms:
                client = legacy_client(forms)
            creating = client is None
            if creating:
                client = Client(
                    client_id=str(device_id),
                    pmys_device_id=device_id,
                    join_time=timezone.now(),
                )
            client.pmys_device_id = device_id
            if "ip_address" in inventory:
                client.ip_address = str(ip_address(ip)) if ip else None
            if mac:
                client.mac_address = forms[0] if forms else mac
            if "users" in inventory:
                client.username = ", ".join(users)[:150]
            if hostname:
                client.hostname = hostname[:255]
            if (
                telemetry.get("settings")
                and not client.settings_task_id
                and not client.settings_status
            ):
                apply_settings(client, telemetry["settings"])
            update_progress(client, telemetry)
            client.last_request_time = timezone.now()
            try:
                client.save(force_insert=creating)
            except IntegrityError:
                if not creating:
                    raise
                return JsonResponse({"error": "Device identity conflict"}, status=409)
            update_integrity(client, digest)
            if (
                client.is_active
                and changed
                and not client.active_task_id
                and client.settings_status != "pending"
                and ready_for_changes(client, telemetry)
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


def scan_errors(payload):
    errors = payload.get("errors", [])
    if not isinstance(errors, list) or any(not isinstance(item, dict) for item in errors):
        raise ValueError
    if payload.get("cancelled"):
        return [
            item
            for item in errors
            if item.get("error") not in ("InterruptedError", "Model analysis cancelled")
        ]
    return errors


def scan_error_message(errors, cause=None):
    reasons = (
        (
            ("agent restarted",),
            "Ajan yeniden başlatıldığı için tarama yarıda kaldı. Taramayı yeniden başlatın.",
        ),
        (
            ("delivery limit", "16 mib boyut sınırını"),
            "Tarama sonucu gönderim sınırını aştı. Klasörleri ayrı ayrı tarayın.",
        ),
        (
            ("onaylanmış tarama dizini bulunmuyor",),
            "İstemcide izinli tarama dizini bulunmuyor. Yerel yönetici /etc/pmys-agent/scan-roots dosyasına mevcut bir dizin eklemeli.",
        ),
        (
            ("yerel yetki dosyasının sahibi",),
            "İstemcideki /etc/pmys-agent/scan-roots dosyası root kullanıcısına ait olmalı. Grup ve diğer kullanıcılar dosyaya yazamamalı.",
        ),
        (
            ("yerel tarama dizini geçersiz",),
            "İstemcideki /etc/pmys-agent/scan-roots dosyasında geçersiz bir dizin var. Dizin yollarını kontrol edin.",
        ),
        (
            ("izinli bir tarama dizini bulunamadı",),
            "Seçilen konumda izinli bir tarama dizini bulunamadı. İstemcideki dizin adını ve tarama izinlerini kontrol edin.",
        ),
        (
            ("kapsamının dışında",),
            "Bu hedef için tarama izni yok. İzinli bir dizin veya o dizindeki bir PDF, DOCX, ODT ya da TXT dosyası seçin.",
        ),
        (
            ("permission", "izin verilmedi", "erişim izni", "access denied"),
            "Ajanın dosya veya klasöre erişim iznini kontrol edin.",
        ),
        (("unsupported file", "desteklenmiyor"), "Seçilen dosyanın biçimi desteklenmiyor."),
        (
            ("model", "llama"),
            "Analiz modeli çalıştırılamadı. İstemcideki modeli ve kullanılabilir belleği kontrol edin.",
        ),
        (
            ("bulunamadı", "filenotfound", "no such file"),
            "Dosya veya klasör bulunamadı. İstemcideki yolu kontrol edin.",
        ),
        (
            ("file changed", "filechangederror"),
            "Dosya tarama sırasında değişti. Kaydettikten sonra yeniden tarayın.",
        ),
        (
            ("noreadabletexterror",),
            "PDF içinde okunabilir metin bulunamadı. Görüntü olarak taranmış belgelerde önce metin tanıma (OCR) uygulayın.",
        ),
        (
            ("unicodedecodeerror", "invalidtexterror"),
            "Metin dosyasının karakter kodlaması okunamadı. Dosyayı UTF-8 olarak kaydedip yeniden deneyin.",
        ),
        (
            (
                "decode",
                "encoding",
                "bad zip",
                "badzipfile",
                "filedataerror",
                "not a zip",
                "password",
                "encrypted",
            ),
            "Dosya okunamadı. Dosya biçimini ve parola korumasını kontrol edin.",
        ),
        (
            ("çok büyük", "too large", "size limit", "documenttoolargeerror"),
            "Dosya boyutu tarama sınırını aşıyor.",
        ),
        (
            ("timeout", "timed out", "zaman aşımı"),
            "Tarama zaman aşımına uğradı. Daha az dosyayla yeniden deneyin.",
        ),
        (("geçersiz",), "Tarama yolunu ve seçilen tarama türünü kontrol edin."),
    )
    for value in (cause, errors[0].get("error") if errors else None):
        if isinstance(value, str):
            text = value.lower().replace("i\u0307", "i").split("/", 1)[0]
            for markers, message in reasons:
                if any(marker in text for marker in markers):
                    return message
    return "Ajan dosyayı işleyemedi. Dosyanın açılabildiğini ve erişim izinlerini kontrol edin."


def finish_scan(client, status, summary, files, findings, errors):
    if status in ("Idle", "Partial"):
        client.last_scan = timezone.now()
    client.current_status = status
    client.scan_progress = ""
    client.last_scan_summary = summary
    client.last_scan_files = files
    client.last_scan_findings = findings
    client.last_scan_errors = errors
    client.scan_start_time = None
    client.active_task_id = ""
    client.save()
    if findings:
        Notification.objects.create(
            message=f"{client.display_name} taramasında {findings} bulgu kaydedildi."
        )
    if errors:
        SystemLog.objects.create(
            level="WARNING",
            message=f"{client.display_name} taramasında {errors} hata. {summary}",
        )


SCAN_DIRECTORIES = {
    "MASAUSTU": {"Desktop", "Masaüstü", "Masaustu"},
    "BELGELER": {"Documents", "Belgeler"},
    "INDIRILENLER": {"Downloads", "İndirilenler", "Indirilenler"},
}


def requested_files(scope):
    if "files" in scope:
        names = scope["files"]
        if not isinstance(names, list) or not names or "path" in scope:
            raise ValueError
        files = {PurePosixPath(checked_text(name)) for name in names}
        return files.__contains__
    roots = set()
    folders = set()
    for target in checked_text(scope.get("path", "HOME")).split(","):
        target = target.strip()
        if target in ("HOME", "ALL"):
            roots.add(PurePosixPath("/"))
        elif target in SCAN_DIRECTORIES:
            folders.update(SCAN_DIRECTORIES[target])
        else:
            root = PurePosixPath(target)
            if root.anchor != "/" or ".." in root.parts:
                raise ValueError
            roots.add(root)
    return lambda path: (
        not folders.isdisjoint(path.parts[:-1]) or any(path.is_relative_to(root) for root in roots)
    )


def scoped_scan(payload, scope):
    if not isinstance(scope, dict):
        raise ValueError
    mode, code = scan_options(scope["scan_mode"], scope["module_code"])
    actual = scan_options(payload.get("scan_mode", mode), payload.get("module_code", code))
    if actual != (mode, code):
        raise ValueError
    entries = payload.get("files", [] if payload.get("cancelled") else None)
    if not isinstance(entries, list):
        raise ValueError
    includes = requested_files(scope)
    for entry in entries:
        if not isinstance(entry, dict):
            raise ValueError
        name = checked_text(entry["file_path"])
        path = PurePosixPath(name)
        if path.anchor != "/" or ".." in path.parts or str(path) != name or not includes(path):
            raise ValueError
    return {**payload, "scan_mode": mode, "module_code": code}


SCAN_CATEGORIES = {
    1: ("with_kvkk",),
    2: ("with_rekabet",),
    3: ("with_kvkk", "with_rekabet"),
}


def _scan_finding(client, path, mode, categories, issue):
    if not isinstance(issue, dict) or isinstance(issue.get("score"), bool):
        raise ValueError
    score = float(issue.get("score", 0))
    if not isfinite(score):
        raise ValueError
    if issue.get("method") == "BASIC_SCAN" and score <= 1:
        score *= 100
    law = issue.get("model_kanun_adi", categories[0] if len(categories) == 1 else None)
    if law not in categories:
        raise ValueError("Result belongs to a different module")
    return Violation(
        client=client,
        file_path=path,
        scan_mode=mode,
        method=checked_text(issue.get("method", "AI_ANALYSIS"), 50),
        pii_type=checked_text(issue.get("entity", "RISK_FOUND"), 100),
        explanation=checked_text(issue.get("description") or issue.get("explanation") or ""),
        risk_level=checked_text(issue.get("risk_level", "BELİRSİZ"), 20),
        risk_score=max(0, min(100, score)),
        module_code=1 if law == "with_kvkk" else 2,
        law_category=law,
    )


def apply_scan(client, payload):
    mode, module_code = scan_options(
        payload.get("scan_mode", "basic"), payload.get("module_code", 1)
    )
    files = payload.get("files", [])
    errors = scan_errors(payload)
    if not isinstance(files, list) or any(not isinstance(entry, dict) for entry in files):
        raise ValueError
    categories = SCAN_CATEGORIES[module_code]
    unique = {}
    for entry in files:
        path = checked_text(entry["file_path"])
        if path in unique and unique[path] != entry:
            raise ValueError
        unique[path] = entry
    if any(optional_text(item.get("file_path")) in unique for item in errors):
        raise ValueError
    inspected, removed, findings = [], [], []
    for path, entry in unique.items():
        deleted = entry.get("deleted", False)
        results = entry.get("results", [] if deleted else None)
        if (
            not path.strip()
            or not isinstance(deleted, bool)
            or not isinstance(results, list)
            or (deleted and results)
        ):
            raise ValueError
        if deleted:
            removed.append(path)
            continue
        inspected.append(path)
        for issue in results:
            findings.append(_scan_finding(client, path, mode, categories, issue))
    for paths, restrict in ((inspected, module_code != 3), (removed, False)):
        old = Violation.objects.filter(client=client)
        if restrict:
            old = old.filter(category_filter("kvkk" if module_code == 1 else "rekabet"))
        for start in range(0, len(paths), 500):
            old.filter(file_path__in=paths[start : start + 500]).delete()
    Violation.objects.bulk_create(findings, batch_size=250)
    if payload.get("cancelled"):
        status = "Cancelled"
        summary = "Tarama iptal edildi."
        if inspected:
            summary += " İptalden önce incelenen dosyaların sonuçları kaydedildi."
    elif errors:
        status = "Partial" if inspected or removed else "Failed"
        summary = scan_error_message(errors)
    else:
        status = "Idle"
        if inspected:
            summary = (
                "Tarama tamamlandı." if findings else "İncelenen dosyalarda bulguya rastlanmadı."
            )
        elif removed:
            summary = ""
        else:
            summary = "Seçilen konumda taranabilecek dosya bulunamadı."
    if removed:
        summary = f"{summary} Silinen {len(removed)} dosyanın kayıtları kaldırıldı.".strip()
    finish_scan(client, status, summary, len(inspected), len(findings), len(errors))


def _apply_settings_result(client, payload, status, success):
    if status == "cancelled" or payload.get("cancelled"):
        client.settings_status = "cancelled"
    elif success:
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


def _apply_scan_result(client, data, payload, status):
    cancelled = status == "cancelled" or payload.get("cancelled", False)
    if status is None and not data["success"] and client.current_status == "Cancelled":
        cancelled = True
    if not cancelled and not data["success"]:
        errors = scan_errors(payload)
        reason = scan_error_message(errors, data.get("error") or payload.get("error"))
        finish_scan(client, "Failed", reason, 0, 0, max(1, len(errors)))
        return
    if cancelled:
        payload = {**payload, "cancelled": True}
    if "scan_request" not in data:
        apply_scan(client, payload)
        return
    try:
        with transaction.atomic():
            apply_scan(client, scoped_scan(payload, data["scan_request"]))
    except (KeyError, TypeError, ValueError, OverflowError):
        client.refresh_from_db()
        finish_scan(
            client,
            "Failed",
            "Tarama sonucu doğrulanamadı. Önceki bulgular korundu. Taramayı yeniden başlatın.",
            0,
            0,
            1,
        )


@require_POST
def result(request):
    try:
        data = body(request)
        device_id = UUID(str(data["device_id"]))
        task_id = checked_text(data["task_id"], 128)
        payload = data.get("result", {})
        action = data.get("action")
        status = data.get("status")
        if (
            not task_id.strip()
            or not isinstance(payload, dict)
            or action not in ("start-scan", "update-settings")
            or not isinstance(data.get("success"), bool)
            or not isinstance(payload.get("cancelled", False), bool)
            or status not in (None, "succeeded", "failed", "cancelled")
            or (status is not None and (status == "succeeded") != data["success"])
            or (data["success"] and payload.get("cancelled"))
        ):
            raise ValueError
        content = json.dumps(
            [action, data["success"], status, data.get("error") or "", payload],
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )
        digest = sha256(content.encode()).hexdigest()
        with transaction.atomic():
            receipt, created = TaskReceipt.objects.get_or_create(
                task_id=task_id, defaults={"device_id": device_id, "result_digest": digest}
            )
            if not created:
                if receipt.device_id != device_id:
                    raise ValueError
                if receipt.result_digest is not None and receipt.result_digest != digest:
                    return JsonResponse(
                        {"error": "Bu görev için farklı bir sonuç kaydedilmiş."}, status=409
                    )
                return JsonResponse({"ok": True, "duplicate": True})
            client = Client.objects.select_for_update().get(pmys_device_id=device_id)
            if task_owners(task_id).exclude(pk=client.pk).exists():
                raise ValueError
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
                _apply_settings_result(client, payload, status, data["success"])
            elif action == "start-scan":
                _apply_scan_result(client, data, payload, status)
        return JsonResponse({"ok": True})
    except (KeyError, ValueError, TypeError, OverflowError, Client.DoesNotExist):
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
