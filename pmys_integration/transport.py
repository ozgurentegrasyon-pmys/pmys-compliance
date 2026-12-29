import json
import os
from re import fullmatch

import requests
from django.db.models import Q
from django.utils import timezone

from clients.models import Client
from .common import submit_task
from .models import TaskReceipt


QUEUE_ERRORS = (ConnectionError, TimeoutError, requests.RequestException, ValueError)


def task_owners(task_id):
    return Client.objects.filter(Q(active_task_id=task_id) | Q(settings_task_id=task_id))


def scan_options(mode, code):
    if not isinstance(mode, str) or mode.lower() not in ("basic", "advanced", "hybrid"):
        raise ValueError
    if type(code) not in (str, int) or str(code) not in ("1", "2", "3"):
        raise ValueError
    return mode.lower(), int(code)


def send_message(client_id, message):
    payload = json.loads(message) if isinstance(message, str) else dict(message)
    client = Client.objects.get(client_id=client_id)
    action = payload.pop("type")
    if action == "cancel-scan":
        if not client.active_task_id:
            return {"status": "idle"}
        response = requests.post(
            os.environ["PMYS_CONTROL_URL"].rstrip("/")
            + "/internal/tasks/"
            + client.active_task_id
            + "/cancel",
            headers={"X-PMYS-Internal": os.environ["PMYS_INTERNAL_TOKEN"]},
            timeout=15,
        )
        response.raise_for_status()
        result = response.json()
        if (
            not isinstance(result, dict)
            or result.get("id", client.active_task_id) != client.active_task_id
        ):
            raise ValueError
        return result
    if action == "start-scan":
        client.scan_start_time = timezone.now()
        payload["timestamp"] = client.scan_start_time.isoformat()
    task = submit_task(client.pmys_device_id, action, payload)
    if not isinstance(task, dict) or task.get("status", "queued") != "queued":
        raise ValueError
    task_id = task.get("id")
    if (
        not isinstance(task_id, str)
        or not fullmatch(r"[a-zA-Z0-9_-]{1,128}", task_id)
        or task_owners(task_id).exists()
        or TaskReceipt.objects.filter(task_id=task_id).exists()
    ):
        raise ValueError
    if action == "start-scan":
        client.active_task_id = task_id
        client.current_status = "Scanning"
        client.scan_progress = ""
        client.save(
            update_fields=["active_task_id", "current_status", "scan_start_time", "scan_progress"]
        )
    return task
