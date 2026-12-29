import os
from datetime import timedelta
from unittest.mock import patch
from uuid import uuid4

from django.test import TestCase
from django.utils import timezone

from clients.models import Client, Notification, SystemLog, Violation
from pmys_integration.models import TaskReceipt


class DeliveryGuardTests(TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, PMYS_INTERNAL_TOKEN="test"))
        self.queue = self.enterContext(patch("pmys_integration.transport.submit_task"))
        self.device = uuid4()

    def post(self, url, data):
        return self.client.post(
            url,
            data,
            content_type="application/json",
            HTTP_X_PMYS_INTERNAL="test",
            HTTP_X_PMYS_USER="operator",
        )

    def heartbeat(self, mac, **telemetry):
        return self.post(
            "/internal/agent/heartbeat",
            {
                "device_id": str(self.device),
                "inventory": {"mac_address": mac, "hostname": "yeni"},
                "telemetry": telemetry,
            },
        )

    def test_legacy_mac_formats_keep_the_device_and_findings_together(self):
        for old in ("AA-BB-CC-DD-EE-01", "aabb.ccdd.ee01", "AABBCCDDEE01"):
            with self.subTest(old=old):
                Client.objects.all().delete()
                client = Client.objects.create(client_id="eski", mac_address=old)
                Violation.objects.create(client=client, file_path="/test.txt", pii_type="EMAIL")
                self.assertEqual(self.heartbeat("aa:bb:cc:dd:ee:01").status_code, 200)
                self.assertEqual(Client.objects.count(), 1)
                linked = Client.objects.get(pmys_device_id=self.device)
                self.assertEqual(linked.violations.count(), 1)
                self.assertEqual(linked.mac_address, "aa:bb:cc:dd:ee:01")
                linked.delete()

    def test_shared_mac_and_placeholder_do_not_assign_someone_elses_history(self):
        for mac, others in (
            ("aa:bb:cc:dd:ee:01", ["AA:BB:CC:DD:EE:01", "aabb.ccdd.ee01"]),
            ("00:00:00:00:00:00", ["00:00:00:00:00:00"]),
            ("ff:ff:ff:ff:ff:ff", ["ff:ff:ff:ff:ff:ff"]),
        ):
            with self.subTest(mac=mac):
                Client.objects.all().delete()
                for i, old in enumerate(others):
                    Client.objects.create(client_id=str(i), mac_address=old, is_active=True)
                self.assertEqual(self.heartbeat(mac, changed_files=["/test.txt"]).status_code, 200)
                self.assertEqual(Client.objects.filter(pmys_device_id=None).count(), len(others))
                self.assertFalse(Client.objects.get(pmys_device_id=self.device).is_active)
        self.queue.assert_not_called()

    def test_new_device_id_cannot_replace_an_unrelated_primary_key(self):
        other = Client.objects.create(
            client_id=str(self.device), pmys_device_id=uuid4(), hostname="ilk"
        )
        self.assertEqual(self.heartbeat("aa:bb:cc:dd:ee:01").status_code, 409)
        original = Client.objects.get()
        self.assertEqual(
            (original.pmys_device_id, original.hostname), (other.pmys_device_id, "ilk")
        )

    def test_invalid_and_reused_identifiers_do_not_leave_pending_work(self):
        client = Client.objects.create(
            client_id="eski", pmys_device_id=self.device, last_request_time=timezone.now()
        )
        TaskReceipt.objects.create(device_id=self.device, task_id="bitmis")
        for task in ("bitmis", "a\x00b", "a/b", "a b", " t "):
            with self.subTest(task=task):
                self.queue.return_value = {"id": task}
                self.assertEqual(
                    self.post(
                        "/update-client-scan/",
                        {
                            "client_id": client.pk,
                            "action": "start",
                        },
                    ).status_code,
                    503,
                )
                self.assertEqual(
                    self.post(
                        "/clients/",
                        {
                            "client_id": client.pk,
                            "is_active": True,
                        },
                    ).status_code,
                    503,
                )
                client.refresh_from_db()
                self.assertFalse(client.active_task_id or client.settings_task_id)
        self.assertFalse(Notification.objects.exists())
        self.assertFalse(SystemLog.objects.exists())

    def test_offline_since_page_load_prevents_start_and_reconnection_allows_it(self):
        client = Client.objects.create(
            client_id="eski",
            pmys_device_id=self.device,
            last_request_time=timezone.now() - timedelta(seconds=91),
        )
        self.queue.return_value = {"id": "tarama"}
        command = {"client_id": client.pk, "action": "start"}
        refused = self.post("/update-client-scan/", command)
        self.assertEqual(refused.status_code, 409)
        self.assertIn("çevrimdışı", refused.json()["message"])
        Client.objects.filter(pk=client.pk).update(last_request_time=None)
        self.assertEqual(self.post("/update-client-scan/", command).status_code, 409)
        self.queue.assert_not_called()
        self.assertFalse(Notification.objects.exists())
        self.assertEqual(self.heartbeat("aa:bb:cc:dd:ee:01").status_code, 200)
        self.assertEqual(self.post("/update-client-scan/", command).status_code, 200)
        self.queue.assert_called_once()
