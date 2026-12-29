import os
from datetime import UTC, datetime
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.messages.storage.fallback import FallbackStorage
from django.contrib.sessions.backends.db import SessionStore
from django.db import IntegrityError
from django.test import RequestFactory, TestCase
from django.utils import timezone

from .models import Client, IntegrityViolation, Notification, SystemLog
from .pdf_reports import report_table
from .views.settings import settings_page


class RecordsTests(TestCase):
    def setUp(self):
        env = patch.dict(os.environ, PMYS_INTERNAL_TOKEN="record-test", PMYS_MODULE_ID="compliance")
        env.start()
        self.addCleanup(env.stop)
        self.client.defaults.update(
            HTTP_X_PMYS_INTERNAL="record-test",
            HTTP_X_PMYS_USER="tester",
            HTTP_X_PMYS_ADMINISTRATOR="1",
        )
        self.device = Client.objects.create(client_id="d1", hostname="İdari işler")

    def violation(self, digest="a", resolved=False):
        return IntegrityViolation.objects.create(
            client=self.device, new_hash=digest * 64, is_resolved=resolved
        )

    def approve(self, item, **changes):
        data = {
            "id": item.pk,
            "hash": item.new_hash,
            "detected_at": timezone.localtime(item.detected_at).isoformat(),
            **changes,
        }
        return self.client.post("/api/integrity/resolve/", data, content_type="application/json")

    def test_all_outstanding_changes_are_visible(self):
        first, second = self.violation("a"), self.violation("b")
        self.violation("c", resolved=True)
        response = self.client.get("/integrity/")
        self.assertContains(response, first.new_hash)
        self.assertContains(response, second.new_hash)
        self.assertContains(
            response, 'class="pm-button btn btn-primary btn-sm rounded-pill resolve-btn"', count=2
        )
        self.assertContains(response, "İdari işler bütünlük özeti")

    def test_approval_is_idempotent_and_audited(self):
        item = self.violation()
        self.assertEqual(self.approve(item).status_code, 200)
        self.assertEqual(self.approve(item).status_code, 200)
        item.refresh_from_db()
        self.assertTrue(item.is_resolved)
        self.assertEqual(Notification.objects.count(), 1)
        self.assertIn(self.device.hostname, Notification.objects.get().message)
        self.assertEqual(SystemLog.objects.get().user, "tester")

    def test_stale_and_malformed_approval_do_not_clear_the_warning(self):
        item = self.violation()
        self.assertEqual(self.approve(item, hash="b" * 64).status_code, 409)
        self.assertEqual(self.approve(item, detected_at="2023-01-01T00:00:00Z").status_code, 409)
        self.assertEqual(self.approve(item, id=999).status_code, 404)
        for value in [None, True, {}, -1, "", 1.1, 2**65]:
            self.assertEqual(self.approve(item, id=value).status_code, 400)
        for data in ["[]", "null", "{}", "{"]:
            response = self.client.post(
                "/api/integrity/resolve/", data, content_type="application/json"
            )
            self.assertEqual(response.status_code, 400)
        item.refresh_from_db()
        self.assertFalse(item.is_resolved)
        self.assertFalse(Notification.objects.exists())
        self.assertFalse(SystemLog.objects.exists())

    def test_approval_writes_are_atomic(self):
        item = self.violation()
        with patch(
            "clients.views.integrity.SystemLog.objects.create",
            side_effect=IntegrityError("internal"),
        ):
            with self.assertLogs("clients.views.integrity", level="ERROR"):
                response = self.approve(item)
        self.assertEqual(response.status_code, 503)
        self.assertNotContains(response, "internal", status_code=503)
        item.refresh_from_db()
        self.assertFalse(item.is_resolved)
        self.assertFalse(Notification.objects.exists())

    def test_notification_read_needs_post_and_an_active_session(self):
        item = Notification.objects.create(message="Merhaba")
        url = f"/notifications/mark-viewed/{item.pk}/"
        self.assertEqual(self.client.get(url).status_code, 405)
        self.assertEqual(self.client.post(url, HTTP_X_PMYS_USER="").status_code, 401)
        item.refresh_from_db()
        self.assertFalse(item.viewed)
        self.assertEqual(self.client.post(url).status_code, 200)
        self.assertEqual(self.client.post(url).status_code, 200)
        self.assertFalse(Notification.objects.filter(viewed=False).exists())
        self.assertEqual(self.client.post("/notifications/mark-viewed/809/").status_code, 404)

    def test_poll_returns_only_changes_without_reloading_the_page(self):
        item = Notification.objects.create(message="Yeni")
        url = "/notifications/"
        revision = self.client.get(url).context["revision"]
        self.assertEqual(self.client.get(url, {"revision": revision}).status_code, 204)
        self.client.post(f"/notifications/mark-viewed/{item.pk}/")
        part = self.client.get(url, {"revision": revision})
        self.assertContains(part, 'id="notificationList"')
        self.assertNotContains(part, 'id="notifSearch"')
        self.assertNotContains(part, "notification-unread")
        Notification.objects.create(message="İkinci")
        self.assertContains(self.client.get(url, {"revision": part.context["revision"]}), "İkinci")

    def test_notification_poll_detects_a_corrected_message_or_timestamp(self):
        item = Notification.objects.create(message="İlk bildirim")
        url = "/notifications/"
        revision = self.client.get(url).context["revision"]
        Notification.objects.filter(pk=item.pk).update(message="Düzeltilmiş bildirim")
        corrected = self.client.get(url, {"revision": revision})
        self.assertContains(corrected, "Düzeltilmiş bildirim")
        revision = corrected.context["revision"]
        stamp = datetime(2026, 12, 17, 22, 35, tzinfo=UTC)
        Notification.objects.filter(pk=item.pk).update(created_at=stamp)
        with timezone.override("Europe/Istanbul"):
            updated = self.client.get(url, {"revision": revision})
        self.assertContains(updated, "18.12.2026 01:35")
        self.assertEqual(
            self.client.get(url, {"revision": updated.context["revision"]}).status_code, 204
        )

    def test_read_all_excludes_newer_messages(self):
        first = Notification.objects.create(message="İlk")
        second = Notification.objects.create(message="Sonraki")
        url = "/notifications/mark-viewed/0/"
        self.assertEqual(self.client.post(url, {"through": "abc"}).status_code, 400)
        self.assertEqual(self.client.post(url, {"through": first.pk}).status_code, 200)
        self.assertEqual(Notification.objects.get(viewed=False), second)
        self.assertEqual(self.client.post(url).status_code, 200)
        self.assertFalse(Notification.objects.filter(viewed=False).exists())

    def test_notification_list_uses_local_time_and_stable_order(self):
        Notification.objects.bulk_create([Notification(message=str(i)) for i in range(103)])
        stamp = datetime(2026, 12, 17, 22, 35, tzinfo=UTC)
        Notification.objects.update(created_at=stamp)
        with timezone.override("Europe/Istanbul"):
            result = self.client.get("/notifications-list/").json()
        self.assertEqual(len(result), 100)
        self.assertEqual(result[0]["message"], "102")
        self.assertEqual(result[0]["created_at"], "18/12/2026 01:35")

    def test_rollback_does_not_broadcast(self):
        with patch("clients.signals.get_channel_layer") as layer:
            with self.captureOnCommitCallbacks(execute=False) as callbacks:
                Notification.objects.create(message="Planlandı")
            layer.assert_not_called()
            self.assertEqual(len(callbacks), 1)

    def test_notifications_keep_one_hundred_and_publish_istanbul_time(self):
        Notification.objects.bulk_create([Notification(message=str(i)) for i in range(104)])
        with patch("clients.signals.async_to_sync") as send, timezone.override("Europe/Istanbul"):
            with self.captureOnCommitCallbacks(execute=True):
                item = Notification.objects.create(message="Yeni")
        self.assertEqual(Notification.objects.count(), 100)
        self.assertTrue(Notification.objects.filter(pk=item.pk).exists())
        topic, event = send.return_value.call_args.args
        self.assertEqual(topic, "notifications")
        self.assertEqual(event["unread_count"], 100)
        self.assertEqual(
            event["created_at"], timezone.localtime(item.created_at).strftime("%Y-%m-%d %H:%M:%S")
        )

    def test_empty_states_and_forwarded_ip(self):
        self.assertContains(self.client.get("/notifications/"), "Henüz bildirim yok.")
        self.assertContains(self.client.get("/logs/"), "Henüz sistem kaydı yok.")
        self.assertContains(self.client.get("/integrity/"), "Henüz veri yok")
        response = self.client.get("/logs/download/", HTTP_X_FORWARDED_FOR="192.0.2.8, 127.0.0.1")
        self.assertIn("Sistem_Log_Raporu_0.pdf", response["Content-Disposition"])
        self.assertEqual(SystemLog.objects.get().ip_address, "192.0.2.8")

    def test_log_pagination_and_export_keep_the_same_records_after_new_events(self):
        SystemLog.objects.bulk_create(
            [SystemLog(level="INFO", message=f"Kayıt {n}") for n in range(61)]
        )
        first = self.client.get("/logs/")
        through = first.context["page_obj"][0].pk
        initial = list(SystemLog.objects.order_by("-created_at", "-pk"))
        SystemLog.objects.create(level="INFO", message="Yeni olay")
        second = self.client.get("/logs/", {"page": 2, "through": through})
        self.assertEqual(list(second.context["page_obj"]), initial[30:60])
        self.assertEqual(second.context["total_logs"], 61)
        self.assertContains(first, f"?page=2&amp;through={through}")
        self.assertContains(second, f"?page=1&amp;through={through}")
        rows = []

        def capture(headers, data, widths):
            rows.extend(data)
            return report_table(headers, rows, widths)

        with patch("clients.views.logs.report_table", side_effect=capture):
            result = self.client.get("/logs/download/", {"count": 30, "through": through})
        self.assertTrue(result.content.startswith(b"%PDF-"))
        self.assertEqual([row[-1] for row in rows], [item.message for item in initial[:30]])
        self.assertGreater(self.client.get("/logs/").context["total_logs"], 61)

    def test_log_snapshot_rejects_invalid_boundaries(self):
        for endpoint in ("/logs/", "/logs/download/"):
            for limit in ("hatali", -1, 2**63):
                with self.subTest(endpoint=endpoint, limit=limit):
                    self.assertEqual(self.client.get(endpoint, {"through": limit}).status_code, 400)
        self.assertFalse(SystemLog.objects.exists())

    def test_log_order_and_pdf_data_match(self):
        SystemLog.objects.bulk_create(
            [
                SystemLog(
                    level="WARNING", user="İdil", ip_address="192.0.2.103", message=f"İşlem {n}"
                )
                for n in range(153)
            ]
        )
        SystemLog.objects.update(created_at=timezone.now())
        page = self.client.get("/logs/?page=1")
        self.assertEqual(page.context["archived_count"], 3)
        self.assertEqual(page.context["page_obj"][0].message, "İşlem 152")
        rows = []

        def capture(headers, data, widths):
            rows.extend(data)
            return report_table(headers, rows, widths)

        with patch("clients.views.logs.report_table", side_effect=capture):
            response = self.client.get("/logs/download/?count=150")
        self.assertTrue(response.content.startswith(b"%PDF-"))
        self.assertEqual(len(rows), 150)
        self.assertIn("İşlem 152", rows[0])
        self.assertIn("Uyarı", rows[0])
        self.assertIn("192.0.2.103", rows[0])
        self.assertIn("İşlem 3", rows[-1])
        self.assertEqual(SystemLog.objects.get(level="ACTION").user, "tester")

    def test_gateway_profile_is_read_only(self):
        response = self.client.get("/settings/")
        self.assertContains(response, "tester")
        self.assertNotContains(response, 'name="password"')
        self.assertEqual(self.client.post("/settings/", {"username": "other"}).status_code, 403)
        self.assertFalse(get_user_model().objects.filter(username="other").exists())
        self.assertFalse(SystemLog.objects.exists())


class LocalProfileTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("ayse", password="test-only-account")
        get_user_model().objects.create_user("diger")

    def update(self, **overrides):
        request = RequestFactory().post(
            "/settings/", {"old_password": "test-only-account", "username": "yeni", **overrides}
        )
        request.session = SessionStore()
        request._messages = FallbackStorage(request)
        request.user = self.user
        response = settings_page(request)
        self.user.refresh_from_db()
        return response

    def test_invalid_password_or_username_does_not_partially_update(self):
        for changes in [
            {"old_password": "wrong"},
            {"password": "new-password", "confirm_password": "other"},
            {"password": "123", "confirm_password": "123"},
            {"confirm_password": "leftover"},
            {"username": "  "},
            {"username": "diger", "password": "test-only-new", "confirm_password": "test-only-new"},
        ]:
            self.update(**changes)
            self.assertEqual(self.user.username, "ayse")
            self.assertFalse(SystemLog.objects.filter(level="ACTION").exists())
        self.assertTrue(self.user.check_password("test-only-account"))

    def test_valid_username_change_is_logged(self):
        self.assertEqual(self.update(username=" yeni ").status_code, 302)
        self.assertEqual(self.user.username, "yeni")
        self.assertEqual(SystemLog.objects.get().user, "yeni")

    def test_password_change_ends_local_session(self):
        response = self.update(
            password="a-test-password!1234", confirm_password="a-test-password!1234"
        )
        self.assertEqual(response.status_code, 302)
        self.assertIn("password_updated", response.url)
        self.assertTrue(self.user.check_password("a-test-password!1234"))
        self.assertEqual(SystemLog.objects.filter(level="ACTION").count(), 2)
