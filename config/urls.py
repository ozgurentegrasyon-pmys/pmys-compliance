from django.urls import include, path

from pmys_integration.common import health

urlpatterns = [
    path("health/", health),
    path("internal/", include("pmys_integration.urls")),
    path("", include("clients.urls")),
    path("clients/", include(("clients.urls", "legacy_clients"), namespace="legacy_clients")),
]
