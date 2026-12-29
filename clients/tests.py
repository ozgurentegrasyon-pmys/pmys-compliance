from datetime import UTC, datetime

from django.utils import timezone
from django.test import TestCase

import json
from types import SimpleNamespace
from unittest.mock import patch

from django.test import RequestFactory
from .models import Client, Notification, Violation
from .views.logs import download_logs_pdf
from .views.reports import generate_pdf_report, get_agent_files_api, violation_detail_api
from .pdf_reports import report_table


class ReportingTests(TestCase):
    def setUp(self):
        self.requests = RequestFactory()
        self.device = Client.objects.create(client_id="d1", hostname="Çalışma <grubu>")
        Client.objects.create(client_id="d2", hostname="Yedek")
        for category, code, filename in [
            (None, 1, "kişisel.txt"),
            ("with_rekabet", 2, "ticaret.txt"),
        ]:
            Violation.objects.create(
                client=self.device,
                file_path=filename,
                law_category=category,
                module_code=code,
                pii_type="Bulgu",
                explanation="Şirket <b> bilgisi",
            )

    def request(self, **params):
        req = self.requests.get("/", params)
        req.user = SimpleNamespace(is_authenticated=True, username="test")
        return req

    def test_kvkk_pdf_uses_its_own_module_and_preserves_plain_text(self):
        with patch("clients.views.reports.report_table", wraps=report_table) as table:
            result = generate_pdf_report(self.request(module="kvkk", mode="full"))
            self.assertEqual(result.status_code, 200)
            self.assertTrue(result.content.startswith(b"%PDF-"))
            self.assertIn("KVKK_Raporu", result["Content-Disposition"])
        self.assertEqual(table.call_count, 1)
        self.assertTrue(Notification.objects.get().message.startswith("KVKK"))

    def test_inventory_includes_devices_without_findings(self):
        received = []

        def capture(headers, rows, widths):
            received.extend(rows)
            return report_table(headers, received, widths)

        with patch("clients.views.reports.report_table", side_effect=capture):
            result = generate_pdf_report(self.request(module="rekabet", mode="agents"))
        self.assertTrue(result.content.startswith(b"%PDF-"))
        self.assertEqual(
            sorted((r[0], r[-1]) for r in received), [("Yedek", 0), ("Çalışma <grubu>", 1)]
        )

    def test_missing_details_are_bad_request_and_unknown_device_is_not_found(self):
        self.assertEqual(violation_detail_api(self.request()).status_code, 400)
        self.assertEqual(
            violation_detail_api(self.request(client_id="d3", file_path="a")).status_code, 404
        )

    def test_legacy_record_has_same_category_in_file_list_and_detail(self):
        files = json.loads(get_agent_files_api(self.request(module="kvkk"), "d1").content)
        self.assertEqual(
            [(f["file_path"], f["law_category"]) for f in files], [("kişisel.txt", "with_kvkk")]
        )
        body = json.loads(
            violation_detail_api(
                self.request(client_id="d1", file_path="kişisel.txt", module="kvkk")
            ).content
        )
        self.assertEqual(body["violations"][0]["module_label"], "KVKK")

    def test_log_report_validates_count(self):
        for value in ["none", "-1", "0", "151"]:
            with self.subTest(value=value):
                self.assertEqual(download_logs_pdf(self.request(count=value)).status_code, 400)
        self.assertTrue(download_logs_pdf(self.request(count=1)).content.startswith(b"%PDF-"))

    def test_full_report_contains_every_matching_finding(self):
        Violation.objects.bulk_create(
            [
                Violation(
                    client=self.device,
                    file_path="test.txt",
                    module_code=1,
                    law_category="with_kvkk",
                    pii_type=f"Kayıt {i:03d}",
                )
                for i in range(301)
            ]
        )
        received = []

        def capture(headers, rows, widths):
            received.extend(rows)
            return report_table(headers, received, widths)

        with patch("clients.views.reports.report_table", side_effect=capture):
            response = generate_pdf_report(
                self.request(module="kvkk", mode="full", client_id="d1", file_path="test.txt")
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            {row[-1].strip() for row in received}, {f"[Kayıt {i:03d}]" for i in range(301)}
        )

    def test_file_list_and_detail_use_the_same_local_date_after_midnight(self):
        stamp = datetime(2026, 12, 4, 21, 15, tzinfo=UTC)
        Violation.objects.filter(file_path="kişisel.txt").update(detected_at=stamp)
        with timezone.override("Europe/Istanbul"):
            files = json.loads(get_agent_files_api(self.request(module="kvkk"), "d1").content)
            detail = json.loads(
                violation_detail_api(self.request(client_id="d1", file_path="kişisel.txt")).content
            )
        self.assertEqual(files[0]["last_detected"], "05.12.2026 00:15:00")
        self.assertEqual(detail["violations"][0]["detected_at"], files[0]["last_detected"])
