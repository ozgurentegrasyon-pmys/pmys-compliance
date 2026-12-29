import os
from unittest.mock import patch
from uuid import uuid4

from django.test import TestCase
from django.utils import timezone

from clients.models import Client, SystemLog, Violation
from pmys_integration.models import TaskReceipt


class ScanResultTests(TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, PMYS_INTERNAL_TOKEN="fixture"))
        self.headers = {"HTTP_X_PMYS_INTERNAL": "fixture", "HTTP_X_PMYS_USER": "admin"}
        self.agent = Client.objects.create(
            client_id="cihaz", pmys_device_id=uuid4(), last_request_time=timezone.now()
        )
        self.document = {"file_path": "/test.txt", "results": [{"entity": "EMAIL"}]}

    def info(self):
        return self.client.get("/client-info/cihaz/", **self.headers).json()["client"]

    def deliver(self, result, status="succeeded", error="", task=None, expected=200):
        response = self.client.post(
            "/internal/agent/result",
            {
                "task_id": task or str(uuid4()),
                "device_id": str(self.agent.pmys_device_id),
                "action": "start-scan",
                "status": status,
                "success": status == "succeeded",
                "error": error,
                "result": result,
            },
            content_type="application/json",
            **self.headers,
        )
        self.assertEqual(response.status_code, expected, response.content)
        return self.info()

    def counts(self, data):
        return tuple(data["last_scan_" + name] for name in ("files", "findings", "errors"))

    def test_empty_folder_and_clean_file_are_different(self):
        self.assertEqual(self.info()["status_label"], "Beklemede")
        self.assertEqual(self.counts(self.info()), (None, None, None))
        empty = self.deliver({"files": []})
        self.assertEqual(empty["status_label"], "Tamamlandı")
        self.assertIn("dosya bulunamadı", empty["last_scan_summary"])
        self.assertEqual(self.counts(empty), (0, 0, 0))
        clean = self.deliver({"files": [{"file_path": "/a.txt", "results": []}]})
        self.assertIn("bulguya rastlanmadı", clean["last_scan_summary"])
        self.assertEqual(self.counts(clean), (1, 0, 0))

    def test_repeated_file_and_delivery_count_once(self):
        task = str(uuid4())
        for _ in range(2):
            data = self.deliver({"files": [self.document] * 2}, task=task)
            self.assertEqual(self.counts(data), (1, 1, 0))
            self.assertEqual(Violation.objects.count(), 1)
        self.assertEqual(TaskReceipt.objects.count(), 1)

    def test_conflicting_results_preserve_both_categories_and_allow_retry(self):
        for code in [1, 2]:
            self.deliver({"files": [self.document], "module_code": code})
        clean = {"file_path": "/test.txt", "results": []}
        deleted = {"file_path": "/test.txt", "deleted": True}
        failed = {"file_path": "/test.txt", "error": "PermissionError"}
        for result in [
            {"files": [clean, deleted]},
            {"files": [self.document, clean]},
            {"files": [clean], "errors": [failed]},
        ]:
            with self.subTest(result=result):
                task = str(uuid4())
                self.deliver(result, task=task, expected=400)
                self.assertFalse(TaskReceipt.objects.filter(task_id=task).exists())
                self.assertEqual(Violation.objects.count(), 2)
        self.deliver({"files": [clean]}, task=task)
        self.assertEqual(Violation.objects.get().module_code, 2)

    def test_deleted_file_does_not_count_as_scanned(self):
        self.deliver({"files": [self.document]})
        self.deliver({"module_code": 2, "files": [self.document]})
        self.assertEqual(Violation.objects.count(), 2)
        removed = self.deliver({"files": [{"file_path": "/test.txt", "deleted": True}]})
        self.assertEqual(self.counts(removed), (0, 0, 0))
        self.assertEqual(removed["last_scan_summary"], "Silinen 1 dosyanın kayıtları kaldırıldı.")
        self.assertFalse(Violation.objects.exists())

    def test_partial_result_hides_private_error_details(self):
        errors = [{"error": "PermissionError: /private/file.txt"}]
        data = self.deliver({"files": [self.document], "errors": errors})
        self.assertEqual(data["status_label"], "Kısmen tamamlandı")
        self.assertEqual(self.counts(data), (1, 1, 1))
        self.assertIn("erişim iznini", data["last_scan_summary"])
        self.assertNotIn("private", data["last_scan_summary"])
        self.assertNotIn("private", SystemLog.objects.get().message)

    def test_failure_does_not_change_previous_completion(self):
        completed = self.deliver({"files": [self.document]})
        for reason, hint in [
            ("Agent restarted while this task was running", "yeniden başlatıldığı"),
            ("FileNotFoundError: /private/data", "bulunamadı"),
            ("FileNotFoundError: Seçilen tarama dizini bulunamadı.", "bulunamadı"),
            ("ValueError: Seçilen konum için izinli bir tarama dizini bulunamadı.", "bulunamadı"),
            ("Task result exceeds the 16 MiB delivery limit", "gönderim sınırını"),
            ("Model file missing: /private/llama", "modeli"),
            ("RuntimeError: /private", "işleyemedi"),
        ]:
            data = self.deliver({}, "failed", reason)
            self.assertEqual(self.counts(data), (0, 0, 1))
            self.assertIn(hint, data["last_scan_summary"])
            self.assertNotIn("private", data["last_scan_summary"])
            self.assertEqual(data["last_scan"], completed["last_scan"])
            self.assertEqual(data["status_label"], "Başarısız")
        self.assertEqual(Violation.objects.count(), 1)

    def test_unreadable_files_explain_the_recovery_for_failed_and_partial_scans(self):
        for error, hint in [
            ("NoReadableTextError", "metin tanıma (OCR)"),
            ("UnicodeDecodeError", "UTF-8"),
            ("InvalidTextError", "UTF-8"),
            ("FileChangedError", "tarama sırasında değişti"),
            ("DocumentTooLargeError", "boyutu tarama sınırını"),
        ]:
            with self.subTest(error=error):
                details = {"error": error + ": /özel/belge"}
                failure = self.deliver(
                    {"errors": [details]}, "failed", "Hiçbir dosya incelenemedi."
                )
                self.assertEqual(failure["current_status"], "Failed")
                self.assertEqual(self.counts(failure), (0, 0, 1))
                partial = self.deliver({"files": [self.document], "errors": [details]})
                self.assertEqual(partial["current_status"], "Partial")
                self.assertEqual(self.counts(partial), (1, 1, 1))
                for state in (failure, partial):
                    self.assertIn(hint, state["last_scan_summary"])
                    self.assertNotIn("özel", state["last_scan_summary"])
        self.assertFalse(SystemLog.objects.filter(message__contains="özel").exists())

    def test_local_scan_permissions_explain_how_to_correct_the_problem(self):
        for reason, hint in [
            (
                "ValueError: Yerel yönetici tarafından onaylanmış tarama dizini bulunmuyor.",
                "scan-roots",
            ),
            ("ValueError: Yerel tarama dizini geçersiz.", "geçersiz bir dizin"),
            (
                "PermissionError: Yerel yetki dosyasının sahibi ve yazma izinleri geçersiz.",
                "root kullanıcısı",
            ),
            ("ValueError: Dosya yolu yerel tarama kapsamının dışında.", "tarama izni yok"),
            (
                "ValueError: Seçilen konum için izinli bir tarama dizini bulunamadı.",
                "izinli bir tarama dizini",
            ),
            ("ValueError: Dosya biçimi desteklenmiyor.", "biçimi desteklenmiyor"),
        ]:
            with self.subTest(reason=reason):
                data = self.deliver({}, "failed", reason + " /kisisel/belge.txt")
                self.assertIn(hint, data["last_scan_summary"])
                self.assertNotIn("kisisel", data["last_scan_summary"])
                self.assertFalse(data["active_task_id"])

    def test_abort_clears_running_state_and_preserves_processed_files(self):
        task = str(uuid4())
        Client.objects.update(current_status="Cancelling", active_task_id=task)
        data = self.deliver({"files": [self.document]}, "cancelled", task=task)
        self.assertEqual(self.counts(data), (1, 1, 0))
        self.assertEqual(data["status_label"], "İptal edildi")
        self.assertFalse(data["active_task_id"])
        self.assertIsNone(data["last_scan"])
        self.assertIn("İptalden önce", data["last_scan_summary"])

    def test_invalid_data_does_not_delete_valid_results_or_consume_receipt(self):
        self.deliver({"files": [self.document]})
        for entry in (
            None,
            {"file_path": "bad\x00path", "results": []},
            {"file_path": "/test.txt", "results": [{"score": True}]},
            {"file_path": "/test.txt", "results": [{"entity": "x" * 101}]},
        ):
            self.deliver({"files": [entry]}, expected=400)
        self.deliver({"errors": ["bad"]}, expected=400)
        self.assertEqual(TaskReceipt.objects.count(), 1)
        self.assertEqual(Violation.objects.count(), 1)

    def test_many_files_and_separate_categories(self):
        files = [
            {"file_path": f"/test-{i}.txt", "results": [{"entity": "EMAIL"}]} for i in range(503)
        ]
        self.deliver({"files": files, "module_code": 1})
        self.deliver({"files": files, "module_code": 2})
        data = self.deliver({"files": [{**file, "results": []} for file in files]})
        self.assertEqual(self.counts(data), (503, 0, 0))
        self.assertEqual(Violation.objects.filter(module_code=2).count(), 503)
        self.assertFalse(Violation.objects.filter(module_code=1).exists())

    def test_heartbeat_progress_belongs_to_the_current_request(self):
        with patch("pmys_integration.transport.submit_task", return_value={"id": "scan"}) as submit:
            response = self.client.post(
                "/update-client-scan/",
                {"client_id": "cihaz", "action": "start", "path": "BELGELER"},
                content_type="application/json",
                **self.headers,
            )
        self.assertEqual(response.status_code, 200)
        stamp = submit.call_args.args[-1]["timestamp"]

        def beat(**updates):
            progress = {"stage": "kvkk", "timestamp": stamp, "processed": 3, "errors": 1, **updates}
            response = self.client.post(
                "/internal/agent/heartbeat",
                {
                    "device_id": str(self.agent.pmys_device_id),
                    "telemetry": {"scan_progress": progress},
                },
                content_type="application/json",
                **self.headers,
            )
            self.assertEqual(response.status_code, 200)
            return self.info()["scan_progress"]

        self.assertEqual(beat(timestamp="previous"), "")
        self.assertEqual(beat(stage="/private"), "")
        self.assertEqual(beat(processed=True), "")
        self.assertEqual(beat(), "KVKK modeli çalışıyor. 3 dosya incelendi. 1 hata oluştu.")
        self.assertEqual(beat(stage="rekabet", processed=0, errors=0), "Rekabet modeli çalışıyor.")
        self.assertEqual(self.deliver({"files": []}, task="scan")["scan_progress"], "")
        self.assertEqual(beat(), "")

    def test_stopping_a_model_is_not_a_file_failure(self):
        for reason in ("InterruptedError", "Model analysis cancelled"):
            with self.subTest(reason=reason):
                data = self.deliver({"errors": [{"error": reason}]}, "cancelled")
                self.assertEqual(self.counts(data), (0, 0, 0))
                self.assertEqual(data["current_status"], "Cancelled")
                self.assertFalse(SystemLog.objects.filter(level="WARNING").exists())

    def test_cancel_does_not_hide_earlier_file_failures(self):
        data = self.deliver(
            {"errors": [{"error": "BadZipFile"}, {"error": "InterruptedError"}]}, "cancelled"
        )
        self.assertEqual(self.counts(data), (0, 0, 1))
        self.assertEqual(SystemLog.objects.filter(level="WARNING").count(), 1)
        data = self.deliver({"errors": [{"error": "InterruptedError"}]}, "failed")
        self.assertEqual(self.counts(data), (0, 0, 1))
