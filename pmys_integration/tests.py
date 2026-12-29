import json
import os
from unittest.mock import patch
from uuid import uuid4
from django.test import TestCase
from django.urls import resolve, reverse
from clients.models import Client, Violation
from .models import TaskReceipt


class IntegrationTests(TestCase):
    def setUp(self):
        self.environment = patch.dict(
            os.environ, {"PMYS_INTERNAL_TOKEN": "module-test-token", "PMYS_MODULE_ID": "compliance"}
        )
        self.environment.start()
        self.addCleanup(self.environment.stop)
        self.headers = {
            "HTTP_X_PMYS_INTERNAL": "module-test-token",
            "HTTP_X_PMYS_USER": "test-admin",
        }
        self.device_id = str(uuid4())
        self.record = Client.objects.create(
            client_id="old-client", pmys_device_id=self.device_id, mac_address="aa:bb:cc:dd:ee:ff"
        )

    def post(self, path, data):
        return self.client.post(
            path, json.dumps(data), content_type="application/json", **self.headers
        )

    def test_gateway_requires_secret_and_user_for_pages(self):
        self.assertEqual(self.client.get("/").status_code, 403)
        self.assertEqual(
            self.client.get("/", HTTP_X_PMYS_INTERNAL="module-test-token").status_code, 401
        )

    def test_existing_heartbeat_updates_network_fields(self):
        response = self.post(
            "/internal/agent/heartbeat",
            {
                "device_id": self.device_id,
                "inventory": {
                    "mac_address": "aa:bb:cc:dd:ee:ff",
                    "ip_address": "192.0.2.3",
                    "users": ["user2"],
                    "hostname": "pmys-client",
                },
                "telemetry": {},
            },
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.record.refresh_from_db()
        self.assertEqual(self.record.ip_address, "192.0.2.3")
        self.assertEqual(self.record.username, "user2")
        self.assertEqual(self.record.hostname, "pmys-client")
        self.assertEqual(self.record.display_name, "pmys-client")
        self.assertEqual(Client.objects.count(), 1)

    def test_headless_device_name_and_risk_counts(self):
        self.record.hostname = "pmys-client"
        self.record.username = ""
        self.record.save()
        Violation.objects.create(
            client=self.record,
            file_path="/tmp/test.txt",
            pii_type="risk",
            module_code=2,
            law_category="with_rekabet",
            risk_score=90,
        )
        for path in ("/", "/clients/", "/reports/", "/competition/"):
            response = self.client.get(path, **self.headers)
            self.assertContains(response, "pmys-client")
        self.assertEqual(response.context["chart_counts"], [1, 0, 0, 0])
        self.assertContains(response, 'label: "RİSK DAĞILIMI"')
        self.assertNotContains(response, "PAZAR PAYI")
        self.assertNotContains(response, 'return seriesName + ": %"')
        self.record.hostname = ""
        self.assertEqual(self.record.display_name, "old-client")

    def test_result_retry_and_clean_file_keep_other_module(self):
        Violation.objects.create(
            client=self.record,
            file_path="/tmp/test.txt",
            pii_type="old",
            module_code=1,
            law_category="with_kvkk",
        )
        Violation.objects.create(
            client=self.record,
            file_path="/tmp/test.txt",
            pii_type="other",
            module_code=2,
            law_category="with_rekabet",
        )
        payload = {
            "device_id": self.device_id,
            "task_id": str(uuid4()),
            "action": "start-scan",
            "success": True,
            "result": {
                "scan_mode": "basic",
                "module_code": 1,
                "files": [{"file_path": "/tmp/test.txt", "results": []}],
            },
        }
        for _ in range(2):
            self.assertEqual(self.post("/internal/agent/result", payload).status_code, 200)
        self.assertEqual(TaskReceipt.objects.count(), 1)
        self.assertEqual(Violation.objects.count(), 1)
        self.assertEqual(Violation.objects.get().law_category, "with_rekabet")

    def test_fractional_score_is_preserved(self):
        payload = {
            "device_id": self.device_id,
            "task_id": str(uuid4()),
            "action": "start-scan",
            "success": True,
            "result": {
                "scan_mode": "basic",
                "module_code": 1,
                "files": [
                    {
                        "file_path": "/tmp/test.txt",
                        "results": [
                            {
                                "entity": "EMAIL",
                                "score": 0.95,
                                "method": "BASIC_SCAN",
                                "model_kanun_adi": "with_kvkk",
                            }
                        ],
                    }
                ],
            },
        }
        self.assertEqual(self.post("/internal/agent/result", payload).status_code, 200)
        self.assertEqual(Violation.objects.get().risk_score, 95)

    def test_original_pages_render_with_gateway_prefix(self):
        for path in (
            "/",
            "/clients/",
            "/reports/",
            "/competition/",
            "/integrity/",
            "/logs/",
            "/notifications/",
        ):
            response = self.client.get(path, **self.headers)
            self.assertEqual(response.status_code, 200, path)
            self.assertContains(response, "/apps/compliance/static/pmys-embed.css")

    def test_navigation_uses_canonical_urls_and_accepts_legacy_links(self):
        response = self.client.get("/", **self.headers)
        self.assertEqual(response.status_code, 200)
        prefix = "/apps/compliance"
        for view, route in [
            ("reports-consolidated", "/"),
            ("clients-page", "/clients/"),
            ("reports-page", "/reports/"),
            ("competition-page", "/competition/"),
            ("integrity-page", "/integrity/"),
        ]:
            self.assertEqual(reverse(view), prefix + route)
            if route != "/":
                self.assertEqual(resolve("/clients" + route).func, resolve(route).func)
        self.assertContains(response, f'href="{prefix}/reports/?id=')
        self.assertNotContains(response, f'href="{prefix}/clients/reports/')
        self.assertNotContains(response, f'href="{prefix}/clients/clients/')
        self.assertContains(response, f'href="{prefix}/integrity/">')

    def test_device_paths_are_not_rewritten_as_gateway_urls(self):
        self.record.scan_path = "/clients/ortak"
        self.record.save(update_fields=["scan_path"])
        Violation.objects.create(
            client=self.record, file_path="/reports/belge.pdf", pii_type="Adres"
        )
        for prefix in ("/apps/compliance", "/api/modules/compliance"):
            with self.subTest(prefix=prefix):
                headers = {**self.headers, "HTTP_X_FORWARDED_PREFIX": prefix}
                listing = self.client.get("/clients/", **headers)
                self.assertContains(listing, 'data-path="/clients/ortak"')
                self.assertContains(listing, f'"{prefix}/update-client-scan/"')
                self.assertContains(listing, f'"{prefix}/clients/"')
                overview = self.client.get("/", **headers)
                self.assertContains(overview, 'title="/reports/belge.pdf"')
                self.assertContains(overview, f'href="{prefix}/reports/?id=old-client"')
