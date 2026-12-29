import os
from unittest.mock import patch
from uuid import uuid4

from django.test import TestCase
from django.utils import timezone

from clients.models import Client, Notification, SystemLog, Violation
from pmys_integration.models import TaskReceipt


class ScanConsistencyTests(TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, PMYS_INTERNAL_TOKEN="fixture"))
        self.client.defaults.update(HTTP_X_PMYS_INTERNAL="fixture", HTTP_X_PMYS_USER="denetim")
        self.agent = Client.objects.create(
            client_id="birim",
            pmys_device_id=uuid4(),
            last_request_time=timezone.now(),
            active_task_id="degisiklik",
            current_status="Scanning",
        )
        self.old = "/home/denetim/Belgeler/İlk & son.txt"
        self.new = "/home/denetim/Belgeler/Yeni #1.txt"
        self.old_issue = Violation.objects.create(
            client=self.agent, file_path=self.old, pii_type="ESKİ"
        )
        self.scope = {"scan_mode": "basic", "module_code": 3, "files": [self.old, self.new]}
        self.removal = {"file_path": self.old, "deleted": True, "results": []}
        self.addition = {
            "file_path": self.new,
            "results": [{"entity": "EPOSTA", "model_kanun_adi": "with_kvkk"}],
        }
        self.result = {"files": [self.removal, self.addition]}
        self.params = {"client_id": self.agent.pk, "file_path": self.old, "module": "kvkk"}

    def deliver(self, result, **updates):
        delivery = {
            "device_id": str(self.agent.pmys_device_id),
            "task_id": self.agent.active_task_id,
            "action": "start-scan",
            "result": result,
            "success": True,
            "status": "succeeded",
            "scan_request": self.scope,
            **updates,
        }
        return self.client.post("/internal/agent/result", delivery, content_type="application/json")

    def test_deletion_and_unreadable_file_complete_only_part_of_the_job(self):
        backup = Violation.objects.create(client=self.agent, file_path=self.new, pii_type="KORU")
        result = {
            "files": [self.removal],
            "errors": [{"file_path": self.new, "error": "PermissionError"}],
        }
        self.assertEqual(self.deliver(result).status_code, 200)
        self.agent.refresh_from_db()
        self.assertEqual(self.agent.current_status, "Partial")
        self.assertEqual((self.agent.last_scan_files, self.agent.last_scan_errors), (0, 1))
        self.assertIn("Silinen 1 dosyanın", self.agent.last_scan_summary)
        self.assertIn("erişim iznini", self.agent.last_scan_summary)
        self.assertEqual(Violation.objects.get(), backup)
        self.assertEqual(self.client.get("/").context["scanned_clients_count"], 1)

    def test_move_keeps_other_devices_and_updates_both_reports(self):
        other = Client.objects.create(client_id="diger", pmys_device_id=uuid4())
        copy = Violation.objects.create(client=other, file_path=self.old, pii_type="KORU")
        Violation.objects.create(
            client=self.agent, file_path=self.old, pii_type="FİYAT", module_code=2
        )
        self.assertEqual(self.deliver(self.result).status_code, 200)
        self.assertTrue(Violation.objects.filter(pk=copy.pk).exists())
        self.assertFalse(self.agent.violations.filter(file_path=self.old).exists())
        self.assertEqual(self.agent.violations.get().file_path, self.new)
        for module, count in (("kvkk", 1), ("rekabet", 0)):
            rows = self.client.get("/agent-files-api/birim/", {"module": module}).json()
            self.assertEqual(len(rows), count)
        self.assertEqual(self.client.get("/generate-pdf/", self.params).status_code, 404)

    def test_different_contents_are_not_a_successful_retry(self):
        self.assertEqual(self.deliver(self.result).status_code, 200)
        stored = self.agent.violations.get()
        other = {"files": [{"file_path": self.new, "results": []}]}
        self.assertEqual(self.deliver(other).status_code, 409)
        self.assertEqual(self.agent.violations.get().pk, stored.pk)
        self.assertEqual(Notification.objects.count(), 1)
        self.assertEqual(TaskReceipt.objects.count(), 1)

    def test_different_final_states_and_actions_do_not_reuse_a_receipt(self):
        self.assertEqual(self.deliver(self.result).status_code, 200)
        for change in ({"action": "update-settings"}, {"status": "cancelled", "success": False}):
            with self.subTest(change=change):
                self.assertEqual(self.deliver(self.result, **change).status_code, 409)
        self.assertTrue(self.deliver(self.result).json()["duplicate"])

    def test_equivalent_retry_with_different_key_order_is_idempotent(self):
        self.assertEqual(self.deliver(self.result).status_code, 200)
        result = {"files": [dict(reversed(list(file.items()))) for file in self.result["files"]]}
        self.assertTrue(self.deliver(result).json()["duplicate"])
        self.assertEqual(TaskReceipt.objects.count(), 1)
        self.assertEqual(Notification.objects.count(), 1)

    def test_older_receipts_do_not_reapply_files(self):
        TaskReceipt.objects.create(
            task_id=self.agent.active_task_id, device_id=self.agent.pmys_device_id
        )
        self.assertTrue(self.deliver(self.result).json()["duplicate"])
        self.assertEqual(self.agent.violations.get(), self.old_issue)

    def test_file_pdf_cannot_silently_switch_to_a_new_scan(self):
        detail = self.client.get("/violation-detail/", self.params).json()
        params = {**self.params, "revision": detail.get("revision", "")}
        self.old_issue.delete()
        Violation.objects.create(client=self.agent, file_path=self.old, pii_type="YENİ")
        self.assertEqual(self.client.get("/generate-pdf/", params).status_code, 409)
        self.assertFalse(Notification.objects.exists())
        self.assertFalse(SystemLog.objects.filter(level="ACTION").exists())
        latest = self.client.get("/violation-detail/", self.params).json()
        self.assertNotEqual(latest["revision"], params["revision"])
        params["revision"] = latest["revision"]
        self.assertTrue(self.client.get("/generate-pdf/", params).content.startswith(b"%PDF-"))
        self.agent.violations.all().delete()
        self.assertEqual(self.client.get("/generate-pdf/", params).status_code, 404)

    def test_revision_detects_changes_to_a_row_without_replacing_it(self):
        detail = self.client.get("/violation-detail/", self.params).json()
        self.agent.violations.update(explanation="Açıklama düzeltildi")
        params = {**self.params, "revision": detail.get("revision", "")}
        self.assertEqual(self.client.get("/generate-pdf/", params).status_code, 409)

    def test_report_revision_only_covers_the_selected_category_and_file(self):
        detail = self.client.get("/violation-detail/", self.params).json()
        self.assertTrue(detail.get("revision"))
        self.assertNotIn("pk", detail["violations"][0])
        self.assertNotIn("raw_response", detail["violations"][0])
        Violation.objects.create(
            client=self.agent, file_path=self.old, pii_type="FİYAT", module_code=2
        )
        Violation.objects.create(client=self.agent, file_path=self.new, pii_type="EPOSTA")
        params = {**self.params, "revision": detail["revision"]}
        self.assertEqual(self.client.get("/generate-pdf/", params).status_code, 200)
        self.assertEqual(
            self.client.get("/generate-pdf/", {"revision": detail["revision"]}).status_code, 400
        )
