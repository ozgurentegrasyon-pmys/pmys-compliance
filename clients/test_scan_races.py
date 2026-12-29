import os
from datetime import timedelta
from unittest.mock import patch
from uuid import uuid4

from django.test import TestCase
from django.utils import timezone

from clients.models import Client, Notification, SystemLog


class ScanRaceTests(TestCase):
    def setUp(self):
        self.enterContext(
            patch.dict(os.environ, PMYS_INTERNAL_TOKEN="test", PMYS_CONTROL_URL="http://test")
        )
        self.device = Client.objects.create(
            client_id="deneme",
            pmys_device_id=uuid4(),
            is_active=True,
            scan_type="advanced",
            module_code=2,
            settings_task_id="settings",
            settings_status="applied",
            last_request_time=timezone.now() - timedelta(minutes=5),
        )
        self.queue = self.enterContext(
            patch("pmys_integration.transport.submit_task", return_value={"id": "new"})
        )
        self.cancel = self.enterContext(patch("pmys_integration.transport.requests.post"))
        self.cancel.return_value.json.return_value = {
            "id": "new",
            "status": "running",
            "cancelled": True,
        }

    def post(self, url, payload):
        return self.client.post(
            url,
            payload,
            content_type="application/json",
            HTTP_X_PMYS_INTERNAL="test",
            HTTP_X_PMYS_USER="operator",
        )

    def heartbeat(self, **telemetry):
        result = self.post(
            "/internal/agent/heartbeat",
            {
                "device_id": str(self.device.pmys_device_id),
                "telemetry": {"changed_files": ["/tmp/test.txt"], **telemetry},
            },
        )
        self.assertEqual(result.status_code, 200)
        self.device.refresh_from_db()

    def stop(self, task):
        return self.post(
            "/update-client-scan/",
            {
                "client_id": self.device.pk,
                "action": "cancel",
                "task_id": task,
            },
        )

    def test_cancel_only_targets_the_task_seen_by_the_operator(self):
        self.heartbeat()
        self.assertEqual(self.device.active_task_id, "new")
        self.assertEqual(self.stop("old").status_code, 409)
        self.cancel.assert_not_called()
        self.assertFalse(Notification.objects.exists())
        self.assertFalse(SystemLog.objects.exists())
        self.assertEqual(self.stop("new").json()["scan"]["current_status"], "Cancelling")
        self.cancel.assert_called_once()

    def test_invalid_cancel_identifier_does_not_stop_a_new_scan(self):
        self.heartbeat()
        for task in [None, "", 1, ["new"], "new\x00"]:
            with self.subTest(task=task):
                self.assertEqual(self.stop(task).status_code, 400)
        self.cancel.assert_not_called()

    def test_conflicting_cancel_confirmation_does_not_freeze_scan(self):
        self.heartbeat()
        for status in ["cancelled", "succeeded", "failed"]:
            self.cancel.return_value.json.return_value = {
                "id": "new",
                "status": status,
                "cancelled": status != "cancelled",
            }
            self.assertEqual(self.stop("new").status_code, 503)
            self.device.refresh_from_db()
            self.assertEqual(self.device.current_status, "Scanning")
        self.assertFalse(Notification.objects.exists())

    def test_busy_agent_never_queues_a_second_scan(self):
        self.heartbeat(status="Scanning")
        self.queue.assert_not_called()
        self.assertTrue(self.device.is_online)
        self.heartbeat(status="Idle")
        self.queue.assert_called_once()

    def test_delayed_changes_from_a_different_scan_scope_wait_for_confirmation(self):
        current = {"scan_mode": "advanced", "module_code": 2, "is_active": True}
        for old in [{"scan_mode": "basic"}, {"module_code": 1}, {"is_active": False}]:
            self.heartbeat(status="Idle", settings={**current, **old})
            self.queue.assert_not_called()
            self.assertTrue(self.device.is_online)
        self.heartbeat(status="Idle", settings=current)
        self.queue.assert_called_once()
        self.assertEqual(self.queue.call_args.args[2]["module_code"], 2)

    def test_absent_task_after_cancel_keeps_terminal_counts_and_summary(self):
        Client.objects.update(
            last_scan=timezone.now(),
            last_scan_files=2,
            last_scan_findings=1,
            last_scan_errors=0,
            last_scan_summary="Tarama tamamlandı.",
        )
        scan = self.stop("old").json()["scan"]
        self.assertEqual(scan["status_label"], "Tamamlandı")
        self.assertEqual(scan["last_scan_summary"], "Tarama tamamlandı.")
        self.assertEqual(scan["last_scan_findings"], 1)
        self.cancel.assert_not_called()
