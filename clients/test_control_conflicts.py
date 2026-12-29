import os
from unittest.mock import patch
from uuid import uuid4

from django.test import TestCase
from django.utils import timezone

from clients.models import Client, SystemLog, Violation
from pmys_integration.models import TaskReceipt


class ControlConflictTests(TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, PMYS_INTERNAL_TOKEN="fixture"))
        self.headers = {"HTTP_X_PMYS_INTERNAL": "fixture", "HTTP_X_PMYS_USER": "operator"}
        self.device = Client.objects.create(
            client_id="merkez",
            pmys_device_id=uuid4(),
            last_request_time=timezone.now(),
        )
        self.queue = self.enterContext(
            patch("pmys_integration.transport.submit_task", return_value={"id": "sync"})
        )
        self.settings = {
            "client_id": "merkez",
            "is_active": True,
            "scan_type": "advanced",
            "module_code": 2,
        }

    def submit(self, url, data):
        return self.client.post(url, data, content_type="application/json", **self.headers)

    def info(self):
        return self.client.get("/client-info/merkez/", **self.headers).json()["client"]

    def deliver(self, task, action, result):
        return self.submit(
            "/internal/agent/result",
            {
                "device_id": str(self.device.pmys_device_id),
                "action": action,
                "task_id": task,
                "success": True,
                "result": result,
            },
        )

    def test_second_operator_cannot_replace_pending_or_confirmed_settings(self):
        initial = self.info().get("settings_revision", "")
        first = self.submit("/clients/", {**self.settings, "expected_revision": initial})
        self.assertEqual(first.status_code, 202)
        self.queue.return_value = {"id": "stale"}
        stale = {**self.settings, "is_active": False, "expected_revision": initial}
        self.assertEqual(self.submit("/clients/", stale).status_code, 409)
        self.assertEqual(self.info()["settings_task_id"], "sync")
        result = {"scan_mode": "advanced", "is_active": True, "module_code": 2}
        self.assertEqual(self.deliver("sync", "update-settings", result).status_code, 200)
        self.assertEqual(self.submit("/clients/", stale).status_code, 409)
        self.assertEqual(self.info()["settings_status"], "applied")
        self.assertEqual(self.queue.call_count, 1)
        changed = {**stale, "expected_revision": self.info()["settings_revision"]}
        self.assertEqual(self.submit("/clients/", changed).status_code, 202)

    def test_heartbeat_only_invalidates_a_draft_if_its_settings_changed(self):
        initial = self.info().get("settings_revision")
        self.assertTrue(initial)
        beat = {"device_id": str(self.device.pmys_device_id), "inventory": {"hostname": "İzmir"}}
        self.assertEqual(self.submit("/internal/agent/heartbeat", beat).status_code, 200)
        self.assertEqual(self.info()["settings_revision"], initial)
        beat["telemetry"] = {
            "settings": {"scan_mode": "hybrid", "module_code": 1, "is_active": True}
        }
        self.assertEqual(self.submit("/internal/agent/heartbeat", beat).status_code, 200)
        self.assertNotEqual(self.info()["settings_revision"], initial)
        self.assertEqual(
            self.submit("/clients/", {**self.settings, "expected_revision": initial}).status_code,
            409,
        )
        self.queue.assert_not_called()

    def test_queue_cannot_attach_another_devices_unfinished_request(self):
        Client.objects.create(
            client_id="şube",
            pmys_device_id=uuid4(),
            active_task_id="sync",
            settings_task_id="update",
            settings_status="pending",
        )
        for task in ("sync", "update"):
            self.queue.return_value = {"id": task}
            self.assertEqual(self.submit("/clients/", self.settings).status_code, 503)
            scan = {"client_id": "merkez", "action": "start", "path": "BELGELER"}
            self.assertEqual(self.submit("/update-client-scan/", scan).status_code, 503)
        self.assertFalse(self.info()["active_task_id"])
        self.assertFalse(self.info()["settings_task_id"])
        self.assertFalse(SystemLog.objects.exists())

    def test_misdirected_delivery_does_not_claim_the_owners_receipt(self):
        other = Client.objects.create(
            client_id="şube", pmys_device_id=uuid4(), active_task_id="sync"
        )
        Violation.objects.create(client=self.device, file_path="/rapor.txt", pii_type="TC")
        payload = {"files": [{"file_path": "/rapor.txt", "results": []}]}
        self.assertEqual(self.deliver("sync", "start-scan", payload).status_code, 400)
        self.assertFalse(TaskReceipt.objects.exists())
        self.assertEqual(Violation.objects.count(), 1)
        accepted = self.submit(
            "/internal/agent/result",
            {
                "device_id": str(other.pmys_device_id),
                "action": "start-scan",
                "task_id": "sync",
                "success": True,
                "result": payload,
            },
        )
        self.assertEqual(accepted.status_code, 200)
        self.assertEqual(TaskReceipt.objects.get().device_id, other.pmys_device_id)

    def test_last_scan_remains_visible_while_status_is_unreachable(self):
        Client.objects.update(
            last_scan_summary="Önceki tarama",
            last_scan_files=4,
            last_scan_findings=0,
            last_scan_errors=1,
            scan_progress="Belge okunuyor.",
        )
        page = self.client.get("/clients/", **self.headers)
        self.assertContains(page, 'data-summary="Önceki tarama"')
        self.assertContains(page, 'data-progress="Belge okunuyor."')
        self.assertContains(page, 'data-counts="4 dosya · 0 bulgu · 1 hata"')
