import os
from unittest.mock import patch

from django.test import TestCase
from django.utils import timezone

from .models import Client, IntegrityViolation, Notification, SystemLog, Violation
from .pdf_reports import report_table


class ReportFlowTests(TestCase):
    def setUp(self):
        env = patch.dict(os.environ, {"PMYS_INTERNAL_TOKEN": "test-report-gateway"})
        env.start()
        self.addCleanup(env.stop)
        self.client.defaults.update(
            HTTP_X_PMYS_INTERNAL="test-report-gateway", HTTP_X_PMYS_USER="test"
        )
        self.device = Client.objects.create(
            client_id="test-1",
            hostname="Şişli",
            module_code=3,
            scan_type="hybrid",
            last_request_time=timezone.now(),
        )
        self.other = Client.objects.create(client_id="test-2", module_code=2, is_active=True)
        for code, law, risk in [
            (1, "with_rekabet", 70),
            (2, None, 50),
            (1, "", 20),
            (1, "with_kvkk", 0),
        ]:
            Violation.objects.create(
                client=self.device,
                file_path="/çalışma? & #1.txt",
                law_category=law,
                module_code=code,
                risk_score=risk,
                pii_type="Adres",
                raw_response="GİZLİ KESİT",
                risk_level="BELİRSİZ",
            )

    def test_overview_and_reports_use_the_same_categories_and_device_counts(self):
        response = self.client.get("/")
        stats = response.context["stats"]
        self.assertEqual(
            (stats["kvkk_count"], stats["rekabet_count"], stats["total_violations"]), (2, 2, 4)
        )
        self.assertEqual(
            {a.pk: a.violation_count for a in response.context["agents"]},
            {"test-1": 4, "test-2": 0},
        )
        self.assertContains(response, "Karma")
        self.assertContains(response, "/competition/?id=test-2")
        self.assertContains(response, "/reports/?id=test-1")
        self.assertEqual(self.client.get("/reports/").context["chart_counts"], [0, 0, 1, 1])
        self.assertEqual(self.client.get("/competition/").context["chart_counts"], [1, 1, 0, 0])

    def test_report_detects_replaced_findings_even_when_the_count_stays_the_same(self):
        def snapshot(route):
            response = self.client.get(route)
            agent = next(item for item in response.context["agents"] if item.pk == self.device.pk)
            self.assertContains(response, f'data-count="2" data-latest="{agent.latest_finding}"')
            return agent.latest_finding

        kvkk = snapshot("/reports/")
        rekabet = snapshot("/competition/")
        Violation.objects.filter(pk=kvkk).delete()
        replacement = Violation.objects.create(
            client=self.device,
            file_path="yeni.txt",
            module_code=1,
            law_category="with_kvkk",
            risk_score=84,
            pii_type="Adres",
        )
        self.assertEqual(snapshot("/reports/"), replacement.pk)
        self.assertNotEqual(replacement.pk, kvkk)
        self.assertEqual(snapshot("/competition/"), rekabet)

    def test_recent_scans_distinguish_partial_results_from_a_later_failed_attempt(self):
        self.device.last_scan = timezone.now()
        self.device.current_status = "Partial"
        self.device.last_scan_files = 3
        self.device.last_scan_findings = 1
        self.device.last_scan_errors = 2
        self.device.save()
        response = self.client.get("/")
        self.assertContains(response, "Kısmen tamamlandı")
        self.assertContains(response, "3 dosya · 1 bulgu")
        self.assertContains(response, "2 hata")
        self.device.current_status = "Failed"
        self.device.save()
        response = self.client.get("/")
        self.assertNotContains(response, "Kısmen tamamlandı")
        self.assertNotContains(response, "3 dosya · 1 bulgu")

    def test_presence_is_distinct_from_enabled_monitoring(self):
        for route, expected in [("/reports/", 0), ("/competition/", 1)]:
            response = self.client.get(route)
            self.assertEqual(response.context["active_count"], expected)
            self.assertContains(response, 'title="Çevrimiçi"', count=1)
            self.assertNotContains(response, "MAC: None")

    def test_unverified_devices_are_not_declared_verified(self):
        self.assertNotContains(self.client.get("/"), "Tüm ajanlarda bütünlük doğrulandı")
        IntegrityViolation.objects.create(client=self.device, new_hash="v1", is_resolved=True)
        self.assertEqual(self.client.get("/").context["unchecked_count"], 1)
        IntegrityViolation.objects.create(client=self.other, new_hash="v2", is_resolved=True)
        self.assertEqual(self.client.get("/").context["unchecked_count"], 0)
        IntegrityViolation.objects.create(client=self.device, new_hash="v3", is_resolved=False)
        self.assertEqual(self.client.get("/").context["integrity_count"], 1)

    def test_chart_accounts_for_all_types_and_escapes_labels(self):
        for name in ["A", "B", "C", "D", "E", "F", "Satır\nsonu"]:
            Violation.objects.create(client=self.device, file_path=name, pii_type=name)
        response = self.client.get("/")
        series = response.context["risk_distribution"]
        self.assertEqual(sum(row["count"] for row in series), 11)
        self.assertEqual(series[-1]["pii_type"], "Diğer")

    def test_unknown_device_and_category_are_rejected(self):
        for path in ["/agent-files-api/missing/", "/generate-pdf/?client_id=missing"]:
            self.assertEqual(self.client.get(path).status_code, 404)
        for path in ["/agent-files-api/test-1/", "/violation-detail/", "/generate-pdf/"]:
            response = self.client.get(
                path, {"client_id": "test-1", "file_path": "a", "module": "wrong"}
            )
            self.assertEqual(response.status_code, 400)
        self.assertFalse(Notification.objects.exists())
        self.assertFalse(SystemLog.objects.exists())

    def test_masked_source_and_debug_fields_stay_out_of_details(self):
        response = self.client.get(
            "/violation-detail/",
            {"client_id": "test-1", "file_path": "/çalışma? & #1.txt", "module": "rekabet"},
        )
        body = response.json()
        self.assertEqual(len(body["violations"]), 2)
        self.assertNotIn("debug_count", body["client_info"])
        self.assertEqual(SystemLog.objects.get().user, "test")
        self.assertTrue(all("raw_response" not in row for row in body["violations"]))
        self.assertEqual({row["risk_level"] for row in body["violations"]}, {"Kritik", "Yüksek"})

    def test_file_report_needs_the_device_and_current_findings(self):
        path = "/çalışma? & #1.txt"
        Violation.objects.create(client=self.other, file_path=path, pii_type="Adres")
        self.assertEqual(self.client.get("/generate-pdf/", {"file_path": path}).status_code, 400)
        scope = {"file_path": path, "client_id": self.other.pk, "module": "rekabet"}
        self.assertEqual(self.client.get("/generate-pdf/", scope).status_code, 404)
        self.assertFalse(Notification.objects.exists())
        self.assertFalse(SystemLog.objects.exists())
        scope["module"] = "kvkk"
        self.assertEqual(self.client.get("/generate-pdf/", scope).status_code, 200)

    def test_pdf_validates_scope_and_matches_risk_chart(self):
        for options in [{"file_path": ""}, {"client_id": ""}, {"file_path": "x", "mode": "agents"}]:
            self.assertEqual(self.client.get("/generate-pdf/", options).status_code, 400)
        rows = []

        def capture(headers, data, widths):
            rows.extend(data)
            return report_table(headers, rows, widths)

        with patch("clients.views.reports.report_table", side_effect=capture):
            response = self.client.get(
                "/generate-pdf/",
                {"module": "kvkk", "file_path": "/çalışma? & #1.txt", "client_id": "test-1"},
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual({row[3] for row in rows}, {"Düşük", "Orta"})
        self.assertEqual(SystemLog.objects.get().user, "test")

    def test_large_explanation_does_not_break_export(self):
        Violation.objects.create(
            client=self.device,
            file_path="uzun.txt",
            pii_type="Fiyat",
            explanation="Tarama bulgusu " * 1500,
        )
        result = self.client.get("/generate-pdf/", {"client_id": "test-1"})
        self.assertTrue(result.content.startswith(b"%PDF-"))
