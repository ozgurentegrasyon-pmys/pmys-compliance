from django.urls import path
from .views import (
    dashboard,
    agents,
    reports,
    notifications,
    auth,
    integrity,
    logs,
    settings,
    bilgi,
)

urlpatterns = [
    path("", dashboard.dashboard_view, name="reports-consolidated"),
    path("login/", auth.login_page, name="login-page"),
    path("logout/", auth.logout_view, name="logout"),
    path("clients/", agents.clients_page, name="clients-page"),
    path("notifications/", notifications.notifications_page, name="notifications-page"),
    path("notifications-list/", notifications.notifications_list, name="notifications-list"),
    path(
        "notifications/mark-viewed/<int:notif_id>/",
        notifications.mark_viewed,
        name="mark-viewed",
    ),
    path("client-info/<str:client_id>/", agents.client_info),
    path("reports/", reports.reports_page, {"module": "kvkk"}, name="reports-page"),
    path(
        "competition/", reports.reports_page, {"module": "rekabet"}, name="competition-page"
    ),
    path(
        "reports-consolidated/",
        dashboard.dashboard_view,
        {"module": "overview"},
        name="reports-consolidated-alias",
    ),
    path("generate-pdf/", reports.generate_pdf_report, name="generate-pdf"),
    path("violation-detail/", reports.violation_detail_api, name="violation-detail-api"),
    path(
        "agent-files-api/<str:client_id>/",
        reports.get_agent_files_api,
        name="agent-files-api",
    ),
    path("update-client-scan/", agents.update_client_scan, name="update-client-scan"),
    path("delete-client/<str:client_id>/", agents.delete_client, name="delete-client"),
    path("integrity/", integrity.integrity_page, name="integrity-page"),
    path(
        "api/integrity/resolve/",
        integrity.resolve_integrity_api,
        name="integrity-resolve-api",
    ),
    path("logs/", logs.logs_page, name="logs-page"),
    path("logs/download/", logs.download_logs_pdf, name="logs-download"),
    path("settings/", settings.settings_page, name="settings-page"),
    path("how-it-works/", bilgi.how_it_works_page, name="how-it-works"),
]
