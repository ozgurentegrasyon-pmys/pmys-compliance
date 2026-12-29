import os
from unittest.mock import patch
from uuid import uuid4

from django.test import TestCase
from django.utils import timezone

from clients.models import Client, SystemLog, Violation
from pmys_integration.models import TaskReceipt


class ScanScopeTests(TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, PMYS_INTERNAL_TOKEN="fixture"))
        self.stamp = timezone.now()
        self.agent = Client.objects.create(
            client_id="istanbul",
            pmys_device_id=uuid4(),
            active_task_id="job",
            current_status="Scanning",
            last_scan=self.stamp,
            scan_start_time=self.stamp,
        )
        self.path = "/home/deneme/Belgeler/önceki.pdf"
        self.issue = Violation.objects.create(
            client=self.agent, file_path=self.path, pii_type="ESKİ"
        )
        self.scope = {"scan_mode": "advanced", "module_code": 1, "path": "BELGELER"}
        self.result = {
            "module_code": 1,
            "scan_mode": "advanced",
            "files": [{"file_path": self.path, "results": []}],
        }

    def receive(self, payload, scope=None, status="succeeded"):
        data = {
            "task_id": "job",
            "device_id": str(self.agent.pmys_device_id),
            "action": "start-scan",
            "status": status,
            "success": status == "succeeded",
            "result": payload,
            "scan_request": self.scope if scope is None else scope,
        }
        response = self.client.post(
            "/internal/agent/result",
            data,
            content_type="application/json",
            HTTP_X_PMYS_INTERNAL="fixture",
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.agent.refresh_from_db()
        return response.json()

    def assert_rejected(self):
        self.assertEqual(self.agent.current_status, "Failed")
        self.assertEqual(self.agent.last_scan, self.stamp)
        self.assertEqual(self.agent.last_scan_errors, 1)
        self.assertEqual(self.agent.active_task_id, "")
        self.assertEqual(list(Violation.objects.values_list("pk", flat=True)), [self.issue.pk])
        self.assertEqual(TaskReceipt.objects.count(), 1)
        self.assertNotIn(self.path, SystemLog.objects.get(level="WARNING").message)

    def test_wrong_category_cannot_overwrite_previous_findings(self):
        self.receive(self.result, {**self.scope, "module_code": 2})
        self.assert_rejected()
        self.assertTrue(self.receive(self.result)["duplicate"])
        self.assert_rejected()

    def test_wrong_scan_method_is_not_reported_as_a_success(self):
        self.receive({**self.result, "scan_mode": "basic"})
        self.assert_rejected()

    def test_unrequested_deletion_rejects_whole_batch_even_when_cancelled(self):
        scope = {
            "files": ["/home/deneme/Belgeler/yeni.pdf"],
            "scan_mode": "advanced",
            "module_code": 1,
        }
        self.receive(
            {
                **self.result,
                "files": [
                    {"file_path": scope["files"][0], "results": [{"entity": "FİYAT"}]},
                    {"file_path": self.path, "deleted": True},
                ],
            },
            scope,
            "cancelled",
        )
        self.assert_rejected()

    def test_folder_prefix_is_not_an_ancestor(self):
        self.receive(self.result, {**self.scope, "path": "/home/deneme/Belge"})
        self.assert_rejected()

    def test_named_folder_and_absolute_folder_can_share_one_request(self):
        scope = {**self.scope, "path": "/paylasim/Kayit,INDIRILENLER,BELGELER"}
        paths = [self.path, "/home/deneme/Downloads/özet.pdf", "/paylasim/Kayit/2026/a.txt"]
        self.receive(
            {**self.result, "files": [{"file_path": p, "results": []} for p in paths]}, scope
        )
        self.assertEqual(self.agent.last_scan_files, 3)
        self.assertEqual(self.agent.current_status, "Idle")
        self.assertFalse(Violation.objects.exists())

    def test_empty_success_payload_cannot_become_an_empty_folder(self):
        self.receive({})
        self.assert_rejected()

    def test_combined_scan_requires_the_category_of_each_finding(self):
        files = [{"file_path": self.path, "results": [{"entity": "EPOSTA"}]}]
        self.receive(
            {**self.result, "module_code": 3, "files": files}, {**self.scope, "module_code": 3}
        )
        self.assert_rejected()

    def test_known_request_supplies_legacy_result_defaults(self):
        files = [{"file_path": self.path, "results": [{"entity": "FİYAT"}]}]
        self.receive({"files": files}, {**self.scope, "module_code": 2})
        new = Violation.objects.get(pii_type="FİYAT")
        self.assertEqual((new.scan_mode, new.law_category), ("advanced", "with_rekabet"))
        self.assertTrue(Violation.objects.filter(pk=self.issue.pk).exists())

    def test_queued_cancellation_without_payload_keeps_previous_findings(self):
        self.receive({}, status="cancelled")
        self.assertEqual(self.agent.current_status, "Cancelled")
        self.assertEqual(self.agent.last_scan, self.stamp)
        self.assertTrue(Violation.objects.filter(pk=self.issue.pk).exists())

    def test_agent_delivery_limit_has_specific_recovery(self):
        self.receive(
            {"error": "ValueError: Görev sonucu 16 MiB boyut sınırını aşıyor."}, status="failed"
        )
        self.assertIn("gönderim sınırını", self.agent.last_scan_summary)

    def test_changed_file_has_both_reports_without_crossing_devices(self):
        other = Client.objects.create(client_id="ankara", pmys_device_id=uuid4())
        saved = Violation.objects.create(client=other, file_path=self.path, pii_type="DİĞER")
        scope = {"files": [self.path], "scan_mode": "advanced", "module_code": 3}
        issues = [
            {"entity": "EPOSTA", "model_kanun_adi": "with_kvkk", "score": 89},
            {"entity": "FİYAT", "model_kanun_adi": "with_rekabet", "score": 25},
        ]
        result = {"files": [{"file_path": self.path, "results": issues}], "module_code": 3}
        self.receive(result, scope)
        self.assertEqual(self.agent.last_scan_findings, 2)
        headers = {"HTTP_X_PMYS_INTERNAL": "fixture", "HTTP_X_PMYS_USER": "operator"}
        for module, issue in zip(("kvkk", "rekabet"), issues):
            files = self.client.get(
                "/agent-files-api/istanbul/", {"module": module}, **headers
            ).json()
            self.assertEqual(
                [(row["file_path"], row["v_count"]) for row in files], [(self.path, 1)]
            )
            params = {"client_id": self.agent.pk, "file_path": self.path, "module": module}
            findings = self.client.get("/violation-detail/", params, **headers).json()["violations"]
            self.assertEqual([row["pii_type"] for row in findings], [issue["entity"]])
            self.assertEqual(
                self.client.get("/generate-pdf/", params, **headers)["Content-Type"],
                "application/pdf",
            )
        self.assertTrue(Violation.objects.filter(pk=saved.pk).exists())

    def test_invalid_row_during_bulk_write_cannot_remove_previous_findings(self):
        with patch.object(Violation.objects, "bulk_create", side_effect=ValueError):
            self.receive(self.result)
        self.assert_rejected()

    def test_named_folder_does_not_match_the_file_name_or_its_prefix(self):
        self.receive(self.result, {**self.scope, "path": "MASAUSTU,INDIRILENLER"})
        self.assert_rejected()
