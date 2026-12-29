import os
from datetime import timedelta
from importlib import import_module
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import requests
from django.apps import apps
from django.db import connection
from django.test import TestCase
from django.utils import timezone

from clients.models import Client, Scan, Violation


class DeliveryTests(TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, PMYS_INTERNAL_TOKEN="fixture"))
        self.headers = {"HTTP_X_PMYS_INTERNAL": "fixture", "HTTP_X_PMYS_USER": "fixture-admin"}
        self.record = Client.objects.create(
            client_id="fixture", pmys_device_id=uuid4(), last_request_time=timezone.now()
        )
        self.settings = {
            "client_id": "fixture",
            "scan_type": "hybrid",
            "module_code": 2,
            "is_active": True,
        }

    def post(self, path, data):
        return self.client.post(path, data, content_type="application/json", **self.headers)

    def result(self, task, action, success, payload):
        return self.post(
            "/internal/agent/result",
            {
                "device_id": str(self.record.pmys_device_id),
                "task_id": task,
                "action": action,
                "success": success,
                "result": payload,
            },
        )

    def confirmed(self):
        self.record.refresh_from_db()
        return self.record.is_active, self.record.scan_type, self.record.module_code

    def test_settings_queue_error_and_rejection_leave_confirmed_values_untouched(self):
        for failure in (requests.ConnectionError(), ConnectionError(), TimeoutError()):
            with patch("pmys_integration.transport.submit_task", side_effect=failure):
                response = self.post("/clients/", self.settings)
            self.assertEqual(response.status_code, 503)
            self.assertFalse(response.json()["success"])
        self.assertEqual(self.confirmed(), (False, "basic", 1))
        with patch("clients.views.agents.send_message", return_value={"id": "req"}):
            self.assertEqual(self.post("/clients/", self.settings).status_code, 202)
        self.assertEqual(self.confirmed(), (False, "basic", 1))
        self.assertContains(self.client.get("/clients/", **self.headers), "Ajanın onayı bekleniyor")
        Client.objects.filter(pk="fixture").update(active_task_id="other-scan")
        self.assertEqual(self.result("req", "update-settings", False, {}).status_code, 200)
        self.assertEqual(self.confirmed(), (False, "basic", 1))
        self.assertEqual(self.record.settings_status, "failed")
        self.assertEqual(self.record.active_task_id, "other-scan")

    def test_settings_only_latest_matching_ack_is_applied(self):
        with patch("clients.views.agents.send_message", side_effect=[{"id": "old"}, {"id": "new"}]):
            for _ in range(2):
                self.assertEqual(self.post("/clients/", self.settings).status_code, 202)
        confirmed = {"is_active": True, "scan_mode": "hybrid", "module_code": 2}
        self.assertTrue(self.result("old", "update-settings", True, confirmed).json()["superseded"])
        self.assertEqual(self.confirmed(), (False, "basic", 1))
        for _ in range(2):
            self.assertEqual(
                self.result("new", "update-settings", True, confirmed).status_code, 200
            )
        self.assertEqual(self.confirmed(), (True, "hybrid", 2))
        self.assertEqual(
            (self.record.settings_status, self.record.scan_mode), ("applied", "REKABET")
        )

    def test_scan_schedule_error_cancel_complete_and_duplicate(self):
        def schedule(task):
            with patch("pmys_integration.transport.submit_task", return_value={"id": task}):
                self.assertEqual(
                    self.post(
                        "/update-client-scan/",
                        {"client_id": "fixture", "action": "start", "module_code": 3},
                    ).status_code,
                    200,
                )

        def count():
            return self.client.get("/", **self.headers).context["scanned_clients_count"]

        schedule("fail")
        self.assertEqual(count(), 0)
        self.assertEqual(self.result("fail", "start-scan", False, {}).status_code, 200)
        self.assertEqual(count(), 0)
        schedule("cancel")
        partial = {
            "cancelled": True,
            "files": [{"file_path": "fixture.txt", "results": [{"entity": "fixture"}]}],
        }
        self.assertEqual(self.result("cancel", "start-scan", False, partial).status_code, 200)
        self.assertEqual(Violation.objects.count(), 1)
        self.assertEqual(count(), 0)
        schedule("done")
        self.assertTrue(self.result("stale", "start-scan", True, {}).json()["superseded"])
        self.assertEqual(self.result("done", "start-scan", True, {"files": []}).status_code, 200)
        self.assertEqual(count(), 1)
        self.record.refresh_from_db()
        previous = self.record.last_scan
        schedule("again")
        self.result("again", "start-scan", False, {})
        self.result("done", "start-scan", True, {"files": []})
        self.record.refresh_from_db()
        self.assertEqual(self.record.last_scan, previous)

    def test_legacy_migration_recovers_known_completions_and_retains_unrelated_rows(self):
        now = timezone.now()
        stamp = now - timedelta(days=4)
        Client.objects.filter(pk="fixture").update(scan_start_time=now, last_scan=now)
        Scan.objects.create(
            scan_id=2,
            client=self.record,
            start_time=stamp - timedelta(minutes=5),
            end_time=stamp,
            process_time=300,
        )
        Client.objects.create(client_id="never", scan_start_time=now, last_scan=now)
        Client.objects.create(client_id="complete", last_scan=now)
        migrate = import_module(
            "clients.migrations.0019_client_settings_delivery"
        ).recover_completed_scans
        editor = SimpleNamespace(connection=connection)
        migrate(apps, editor)
        migrate(apps, editor)
        self.assertEqual(
            dict(Client.objects.values_list("pk", "last_scan")),
            {"fixture": stamp, "never": None, "complete": now},
        )

    def test_list_dashboard_and_summary_share_cutoff(self):
        now = timezone.now()
        with patch("django.utils.timezone.now", return_value=now):
            for seconds, expected in [
                (None, False),
                (80, True),
                (89, True),
                (90, False),
                (105, False),
                (125, False),
            ]:
                timestamp = now - timedelta(seconds=seconds) if seconds is not None else None
                Client.objects.filter(pk="fixture").update(last_request_time=timestamp)
                listing = self.client.get("/clients/", **self.headers)
                self.assertContains(listing, 'data-online="' + str(expected).lower() + '"')
                self.assertEqual(
                    self.client.get("/internal/summary", **self.headers).json()["connected"],
                    int(expected),
                )
                self.assertEqual(
                    self.client.get("/", **self.headers).context["stats"]["online_clients"],
                    int(expected),
                )

    def test_scan_waits_for_the_agent_and_preserves_the_terminal_result(self):
        for central, success, terminal, accepted in [
            ({"status": "cancelled"}, False, "Cancelled", "Cancelled"),
            ({"status": "running", "cancelled": True}, False, "Cancelled", "Cancelling"),
            ({"status": "succeeded"}, True, "Idle", "Finishing"),
            ({"status": "failed"}, False, "Failed", "Finishing"),
        ]:
            task = str(uuid4())
            operation = {"client_id": self.record.pk, "action": "start"}
            with patch("pmys_integration.transport.submit_task", return_value={"id": task}):
                start = self.post("/update-client-scan/", operation).json()["scan"]
            self.assertTrue(start["scan_start_time"])
            with (
                patch.dict(os.environ, PMYS_CONTROL_URL="http://test"),
                patch("pmys_integration.transport.requests.post") as cancel,
            ):
                cancel.return_value.json.return_value = central
                response = self.post("/update-client-scan/", {**operation, "action": "cancel"})
            self.assertEqual(response.json()["scan"]["current_status"], accepted)
            self.assertEqual(self.post("/update-client-scan/", operation).status_code, 400)
            heartbeat = {
                "device_id": str(self.record.pmys_device_id),
                "telemetry": {"status": "Idle"},
            }
            self.assertEqual(self.post("/internal/agent/heartbeat", heartbeat).status_code, 200)
            self.record.refresh_from_db()
            self.assertEqual(
                (self.record.active_task_id, self.record.current_status), (task, accepted)
            )
            self.assertIsNotNone(self.record.scan_start_time)
            payload = {"cancelled": True} if accepted == "Cancelling" else {}
            self.assertEqual(self.result(task, "start-scan", success, payload).status_code, 200)
            self.assertEqual(self.post("/internal/agent/heartbeat", heartbeat).status_code, 200)
            self.record.refresh_from_db()
            self.assertEqual(
                (
                    self.record.current_status,
                    self.record.active_task_id,
                    self.record.scan_start_time,
                ),
                (terminal, "", None),
            )

    def test_central_cancelled_result_without_agent_payload(self):
        Client.objects.filter(pk=self.record.pk).update(
            active_task_id="queued", current_status="Scanning", scan_start_time=timezone.now()
        )
        result = {
            "device_id": str(self.record.pmys_device_id),
            "task_id": "queued",
            "action": "start-scan",
            "status": "cancelled",
            "success": False,
            "result": {},
        }
        self.assertEqual(self.post("/internal/agent/result", result).status_code, 200)
        self.record.refresh_from_db()
        self.assertEqual(
            (self.record.current_status, self.record.scan_start_time, self.record.last_scan),
            ("Cancelled", None, None),
        )
