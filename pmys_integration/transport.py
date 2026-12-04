import json
import os
import requests
from django.utils import timezone
from clients.models import Client
from .common import submit_task


def send_message(client_id, message):
    payload = json.loads(message) if isinstance(message, str) else message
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
        return response.json()
    task = submit_task(client.pmys_device_id, action, payload)
    if action == "start-scan":
        client.active_task_id = str(task["id"])
        client.current_status = "Scanning"
        client.scan_start_time = timezone.now()
        client.save(update_fields=["active_task_id", "current_status", "scan_start_time"])
    return task
