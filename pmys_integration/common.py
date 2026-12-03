import json
import os
import requests
from django.http import JsonResponse
from django.db import connection
from django.views.decorators.http import require_GET
from django.conf import settings


def body(request):
    try:
        value = json.loads(request.body)
    except (ValueError, UnicodeError):
        raise ValueError("Invalid JSON")
    if not isinstance(value, dict):
        raise ValueError("Expected a JSON object")
    return value


def submit_task(device_id, action, payload):
    if not device_id:
        raise ValueError("This device is not enrolled in PMYS")
    response = requests.post(
        os.environ["PMYS_CONTROL_URL"].rstrip("/") + "/internal/tasks",
        headers={"X-PMYS-Internal": os.environ["PMYS_INTERNAL_TOKEN"]},
        json={
            "device_id": str(device_id),
            "module": settings.PMYS_MODULE_ID,
            "action": action,
            "payload": payload,
        },
        timeout=15,
    )
    response.raise_for_status()
    return response.json()


@require_GET
def health(request):
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            cursor.fetchone()
    except Exception:
        return JsonResponse({"ok": False}, status=503)
    return JsonResponse({"ok": True, "module": settings.PMYS_MODULE_ID})
