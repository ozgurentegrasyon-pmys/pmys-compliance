import os
from unittest.mock import patch
from uuid import uuid4

import requests
from django.test import TestCase
from django.utils import timezone

from clients.models import (
    Client,
    IntegrityViolation,
    Notification,
    SystemLog,
    Violation,
)
from pmys_integration.models import TaskReceipt


class AgentControlTests(TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, PMYS_INTERNAL_TOKEN="test"))
        self.headers = {"HTTP_X_PMYS_INTERNAL": "test", "HTTP_X_PMYS_USER": "test"}
        self.device = Client.objects.create(
            client_id="ozgur",
            hostname="Çalışma",
            pmys_device_id=uuid4(),
            last_request_time=timezone.now(),
            mac_address="aa:bb:cc:dd:ee:ff",
            username="İstemci",
            ip_address="192.0.2.1",
        )
        self.scan = {
            "action": "start",
            "client_id": self.device.pk,
            "path": "MASAUSTU,/tmp/abc",
            "module_code": 2,
        }
        self.heartbeat = {"device_id": str(self.device.pmys_device_id)}
        self.delivery = {
            **self.heartbeat,
            "action": "start-scan",
            "task_id": "task",
            "success": True,
        }
        self.queue = self.enterContext(
            patch("pmys_integration.transport.submit_task", return_value={"id": "task"})
        )

    def post(self, url, data):
        return self.client.post(url, data, content_type="application/json", **self.headers)

    def info(self):
        return self.client.get("/client-info/ozgur/", **self.headers).json()["client"]

    def test_toggle_preserves_the_confirmed_method_and_scope(self):
        Client.objects.filter(pk=self.device.pk).update(scan_type="advanced", module_code=2)
        response = self.post("/clients/", {"client_id": self.device.pk, "is_active": True})
        self.assertEqual(response.status_code, 202)
        self.assertEqual(
            self.queue.call_args.args[-1]["client"],
            {
                "client_id": self.device.pk,
                "is_active": True,
                "scan_type": "advanced",
                "module_code": 2,
            },
        )
        self.assertFalse(self.info()["is_active"])

    def test_integrity_hash_case_does_not_create_an_incident(self):
        IntegrityViolation.objects.create(client=self.device, new_hash="A" * 64, is_resolved=True)
        for value in ["a", "B", "b"]:
            response = self.post(
                "/internal/agent/heartbeat",
                {**self.heartbeat, "telemetry": {"integrity_hash": value * 64}},
            )
            self.assertEqual(response.status_code, 200)
        self.assertEqual(IntegrityViolation.objects.count(), 2)
        self.assertEqual(Notification.objects.count(), 1)
        self.assertEqual(IntegrityViolation.objects.get(is_resolved=False).new_hash, "b" * 64)

    def test_wrong_methods(self):
        for url in ["/update-client-scan/", "/delete-client/ozgur/"]:
            self.assertEqual(self.client.get(url, **self.headers).status_code, 405)
        self.assertEqual(self.post("/client-info/ozgur/", {}).status_code, 405)

    def test_invalid_scan_is_never_queued(self):
        for values in [
            {"action": "stop"},
            {"scan_type": "wrong"},
            {"scan_type": None},
            {"module_code": True},
            {"module_code": 1.2},
            {"module_code": 0},
            {"path": " "},
            {"path": "../folder"},
            {"path": "//"},
            {"path": "/" + "a" * 255},
            {"path": "/tmp,,/home"},
            {"path": "/tmp\x00file"},
        ]:
            with self.subTest(values=values):
                response = self.post("/update-client-scan/", {**self.scan, **values})
                self.assertEqual(response.status_code, 400)
        self.queue.assert_not_called()
        self.assertFalse(SystemLog.objects.exists())
        self.assertFalse(Notification.objects.exists())

    def test_unavailable_directories_are_not_offered_or_queued(self):
        page = self.client.get("/clients/", **self.headers)
        self.assertContains(page, "Tüm izinli dizinler")
        self.assertContains(page, "PDF, DOCX, ODT ve TXT")
        for path in ("/home", "/etc", "/var/www", "/opt", "/root/data", "/data/test/.config"):
            with self.subTest(path=path):
                self.assertNotContains(page, f'value="{path}"')
                reply = self.post("/update-client-scan/", {**self.scan, "path": path})
                self.assertEqual(reply.status_code, 400)
                self.assertIn("izin", reply.json()["message"])
        self.queue.assert_not_called()
        self.assertFalse(self.info()["active_task_id"])
        response = self.post(
            "/update-client-scan/", {**self.scan, "path": "/data01/izinli/test.txt"}
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.queue.call_args.args[-1]["path"], "/data01/izinli/test.txt")

    def test_agent_list_updates_without_duplicating_the_modal(self):
        def current():
            return self.client.get("/clients/?list=1", **self.headers)

        first = current()
        self.assertContains(first, 'data-online="true"')
        self.assertNotContains(first, 'id="clientModal"')
        Client.objects.filter(pk=self.device.pk).update(last_request_time=None)
        Client.objects.create(client_id="yeni", hostname="İkinci cihaz")
        changed = current()
        self.assertContains(changed, 'data-online="false"', count=2)
        self.assertContains(changed, 'data-id="yeni"')
        self.assertIn("no-store", changed.headers["Cache-Control"])
        self.assertEqual(self.client.get("/clients/?list=1").status_code, 403)

    def test_malformed_queue_replies_do_not_leave_a_phantom_scan(self):
        for reply in [
            None,
            {},
            {"id": ""},
            {"id": None},
            {"id": "t", "status": "failed"},
        ]:
            self.queue.return_value = reply
            self.assertEqual(self.post("/update-client-scan/", self.scan).status_code, 503)
            self.assertEqual(
                self.post("/clients/", {"client_id": "ozgur", "is_active": True}).status_code,
                503,
            )
        self.assertFalse(self.info()["active_task_id"])
        self.assertFalse(self.info()["settings_task_id"])

    def test_queue_failure_preserves_status_path_and_audit(self):
        self.queue.side_effect = requests.Timeout("private address")
        response = self.post("/update-client-scan/", self.scan)
        self.assertNotContains(response, "private address", status_code=503)
        self.assertFalse(SystemLog.objects.exists())
        self.assertFalse(Notification.objects.exists())
        self.assertEqual(self.info()["scan_path"], "Desktop")
        self.assertFalse(self.info()["active_task_id"])

    def test_disconnected_and_unregistered_clients(self):
        self.device.pmys_device_id = None
        self.device.save()
        self.assertEqual(self.post("/update-client-scan/", self.scan).status_code, 409)
        self.assertEqual(
            self.post("/clients/", {"client_id": "ozgur", "is_active": False}).status_code,
            409,
        )
        self.assertEqual(
            self.post("/update-client-scan/", {**self.scan, "client_id": "missing"}).status_code,
            404,
        )
        self.queue.assert_not_called()

    def test_repeated_cancel_request_does_not_create_duplicate_events(self):
        self.assertEqual(self.post("/update-client-scan/", self.scan).status_code, 200)
        cancel = {**self.scan, "action": "cancel"}
        with patch("pmys_integration.transport.requests.post") as call:
            call.return_value.json.return_value = {"status": "running", "cancelled": True}
            first = self.post("/update-client-scan/", cancel)
            self.assertEqual(first.status_code, 200)
            counts = (Notification.objects.count(), SystemLog.objects.count())
            repeat = self.post("/update-client-scan/", cancel)
            self.assertEqual(repeat.status_code, 200)
            self.assertEqual(repeat.json()["scan"], first.json()["scan"])
            self.assertEqual((Notification.objects.count(), SystemLog.objects.count()), counts)
            self.assertEqual(call.call_count, 1)

    def test_cancellation_error_rolls_back_and_can_be_retried(self):
        self.post("/update-client-scan/", self.scan)
        cancel = {**self.scan, "action": "cancel"}
        with patch("pmys_integration.transport.requests.post") as call:
            call.return_value.json.return_value = {"status": "unknown"}
            self.assertEqual(self.post("/update-client-scan/", cancel).status_code, 503)
            self.assertEqual(self.info()["current_status"], "Scanning")
            call.return_value.json.return_value = {
                "status": "running",
                "cancelled": True,
            }
            self.assertEqual(self.post("/update-client-scan/", cancel).status_code, 200)
        self.assertEqual(self.info()["current_status"], "Cancelling")

    def test_delete_protects_running_tasks_and_pending_settings(self):
        for fields in [
            {"active_task_id": "scan"},
            {"settings_status": "pending", "active_task_id": ""},
        ]:
            Client.objects.filter(pk=self.device.pk).update(**fields)
            self.assertEqual(self.post("/delete-client/ozgur/", {}).status_code, 409)
        Client.objects.filter(pk=self.device.pk).update(settings_status="applied")
        Violation.objects.create(client=self.device, file_path="/x", pii_type="test")
        self.assertEqual(self.post("/delete-client/ozgur/", {}).status_code, 200)
        self.assertFalse(Violation.objects.exists())
        self.assertEqual(self.post("/delete-client/ozgur/", {}).status_code, 404)
        self.assertEqual(Notification.objects.count(), 1)

    def test_partial_heartbeat_keeps_known_inventory(self):
        self.assertEqual(self.post("/internal/agent/heartbeat", self.heartbeat).status_code, 200)
        state = self.info()
        self.assertEqual(
            (state["mac_address"], state["ip_address"], state["username"]),
            ("aa:bb:cc:dd:ee:ff", "192.0.2.1", "İstemci"),
        )
        self.assertTrue(state["is_online"])
        self.assertEqual(state["integrity_status"], "none")
        self.assertEqual(state["display_name"], "Çalışma")

    def test_invalid_telemetry_and_inventory_do_not_replace_device_data(self):
        for values in [
            {"inventory": []},
            {"telemetry": []},
            {"inventory": {"ip_address": "invalid"}},
            {"inventory": {"users": "abc"}},
            {"inventory": {"users": [None]}},
            {"inventory": {"users": [{"name": "abc"}]}},
            {"inventory": {"hostname": True}},
            {"inventory": {"ip_address": False}},
            {"inventory": {"mac_address": "a\x00b"}},
            {"telemetry": {"integrity_hash": "a\x00"}},
            {"telemetry": {"changed_files": ["/data/a/../b"]}},
            {"telemetry": {"changed_files": "a"}},
            {"telemetry": {"changed_files": ["relative"]}},
        ]:
            with self.subTest(values=values):
                self.assertEqual(
                    self.post(
                        "/internal/agent/heartbeat", {**self.heartbeat, **values}
                    ).status_code,
                    400,
                )
        self.assertEqual(self.info()["username"], "İstemci")

    def test_integrity_history_survives_repeated_changes(self):
        for value in ["a", "a", "b", "c", "c"]:
            self.post(
                "/internal/agent/heartbeat",
                {**self.heartbeat, "telemetry": {"integrity_hash": value}},
            )
        self.assertEqual(
            list(IntegrityViolation.objects.order_by("id").values_list("new_hash", "is_resolved")),
            [("a", True), ("b", False), ("c", False)],
        )
        self.assertEqual(Notification.objects.count(), 2)
        self.assertEqual(self.info()["integrity_status"], "fail")

    def test_auto_scan_retry_updates_heartbeat_and_starts_only_once(self):
        self.device.is_active = True
        self.device.save()
        beat = {
            **self.heartbeat,
            "inventory": {"hostname": "Yeni"},
            "telemetry": {"changed_files": ["/tmp/t", "/tmp/t"]},
        }
        self.queue.side_effect = requests.ConnectionError()
        self.assertEqual(self.post("/internal/agent/heartbeat", beat).status_code, 200)
        self.assertEqual(self.info()["hostname"], "Yeni")
        self.assertFalse(self.info()["active_task_id"])
        self.queue.side_effect = None
        for _ in range(2):
            self.assertEqual(self.post("/internal/agent/heartbeat", beat).status_code, 200)
        self.assertEqual(self.queue.call_count, 2)
        self.assertEqual(self.queue.call_args.args[-1]["files"], ["/tmp/t"])
        self.assertEqual(self.info()["active_task_id"], "task")

    def test_scans_remove_only_corresponding_legacy_findings(self):
        for code in [1, 2]:
            Violation.objects.create(
                client=self.device,
                file_path="/x",
                pii_type="old",
                module_code=code,
                law_category=None,
            )
        files = [{"file_path": "/x", "results": []}]
        self.post(
            "/internal/agent/result",
            {**self.delivery, "result": {"module_code": 2, "files": files}},
        )
        self.assertEqual(list(Violation.objects.values_list("module_code", flat=True)), [1])
        files[0]["deleted"] = True
        self.post(
            "/internal/agent/result",
            {
                **self.delivery,
                "task_id": "delete",
                "result": {"module_code": 2, "files": files},
            },
        )
        self.assertFalse(Violation.objects.exists())

    def test_invalid_results_do_not_erase_findings_or_block_retry(self):
        Violation.objects.create(client=self.device, file_path="/x", pii_type="old")
        for data in [
            {"result": []},
            {"success": "false"},
            {"task_id": None},
            {"action": "unknown"},
            {"result": {"files": [{"file_path": "/x"}]}},
            {"result": {"files": [{"file_path": "/x", "results": [{"score": "NaN"}]}]}},
        ]:
            with self.subTest(data=data):
                self.assertEqual(
                    self.post("/internal/agent/result", {**self.delivery, **data}).status_code,
                    400,
                )
        self.assertFalse(TaskReceipt.objects.exists())
        self.assertTrue(Violation.objects.filter(pii_type="old").exists())
        self.assertEqual(
            self.post(
                "/internal/agent/result",
                {
                    **self.delivery,
                    "result": {"files": [{"file_path": "/x", "results": []}]},
                },
            ).status_code,
            200,
        )
        self.assertFalse(Violation.objects.exists())

    def test_partial_failure_cancellation_and_duplicate(self):
        self.post("/update-client-scan/", self.scan)
        payload = {
            "files": [{"file_path": "/y", "results": [{"entity": "test", "score": 50}]}],
            "errors": [{"file_path": "/x", "error": "unreadable"}],
        }
        for _ in range(2):
            self.assertEqual(
                self.post(
                    "/internal/agent/result", {**self.delivery, "result": payload}
                ).status_code,
                200,
            )
        self.assertEqual(self.info()["current_status"], "Partial")
        self.assertEqual(Notification.objects.filter(message__contains="bulgu").count(), 1)
        self.assertEqual(SystemLog.objects.filter(level="WARNING").count(), 1)
        self.assertEqual(Violation.objects.count(), 1)
        self.assertEqual(
            self.post(
                "/internal/agent/result", {**self.delivery, "device_id": str(uuid4())}
            ).status_code,
            400,
        )

    def test_user_audit_and_settings_telemetry(self):
        active = {"scan_mode": "advanced", "module_code": 2, "is_active": True}
        beat = {**self.heartbeat, "telemetry": {"settings": active}}
        self.assertEqual(self.post("/internal/agent/heartbeat", beat).status_code, 200)
        self.assertTrue(self.info()["is_active"])
        self.assertEqual(self.info()["scan_type"], "advanced")
        self.assertEqual(
            self.post("/clients/", {"client_id": "ozgur", "is_active": False}).status_code,
            202,
        )
        self.assertEqual(SystemLog.objects.get().user, "test")
        beat["telemetry"]["settings"] = {
            "is_active": False,
            "scan_mode": "basic",
            "module_code": 1,
        }
        self.assertEqual(self.post("/internal/agent/heartbeat", beat).status_code, 200)
        self.assertTrue(self.info()["is_active"])
        self.assertEqual(self.info()["settings_status"], "pending")
        self.assertEqual(
            self.post(
                "/internal/agent/result",
                {
                    **self.delivery,
                    "action": "update-settings",
                    "result": beat["telemetry"]["settings"],
                },
            ).status_code,
            200,
        )
        self.assertFalse(self.info()["is_active"])

    def test_heartbeat_after_direct_settings_receipt_does_not_revert_ack(self):
        values = {"is_active": True, "scan_mode": "advanced", "module_code": 2}
        stale = {"is_active": False, "scan_mode": "basic", "module_code": 1}
        ack = {
            **self.delivery,
            "action": "update-settings",
            "status": "succeeded",
            "result": values,
        }
        self.assertEqual(self.post("/internal/agent/result", ack).status_code, 200)
        self.assertEqual(
            self.post(
                "/internal/agent/heartbeat",
                {**self.heartbeat, "telemetry": {"settings": stale}},
            ).status_code,
            200,
        )
        state = self.info()
        self.assertEqual(
            (state["is_active"], state["scan_type"], state["module_code"]),
            (True, "advanced", 2),
        )

    def test_mismatched_terminal_status_cannot_override_confirmed_settings(self):
        for state in ("running", "cancelled", "failed"):
            ack = {
                **self.delivery,
                "status": state,
                "action": "update-settings",
                "result": {
                    "is_active": True,
                    "scan_mode": "advanced",
                    "module_code": 2,
                },
            }
            self.assertEqual(self.post("/internal/agent/result", ack).status_code, 400)
        self.assertFalse(TaskReceipt.objects.exists())
        self.assertFalse(self.info()["is_active"])

    def test_cancelled_settings_leave_last_applied_values_intact(self):
        Client.objects.filter(pk=self.device.pk).update(
            settings_status="pending",
            settings_task_id="task",
            is_active=True,
            scan_type="hybrid",
            module_code=2,
        )
        ack = {
            **self.delivery,
            "action": "update-settings",
            "status": "cancelled",
            "success": False,
            "result": {},
        }
        for _ in range(2):
            self.assertEqual(self.post("/internal/agent/result", ack).status_code, 200)
        stale = {"is_active": False, "scan_mode": "basic", "module_code": 1}
        self.assertEqual(
            self.post(
                "/internal/agent/heartbeat",
                {**self.heartbeat, "telemetry": {"settings": stale}},
            ).status_code,
            200,
        )
        state = self.info()
        self.assertEqual(
            (state["is_active"], state["scan_type"], state["module_code"]),
            (True, "hybrid", 2),
        )
        self.assertEqual(state["settings_status"], "cancelled")
        self.assertEqual(state["settings_feedback"], "Ayar değişikliği iptal edildi.")
        self.assertEqual(SystemLog.objects.filter(level="INFO").count(), 1)
