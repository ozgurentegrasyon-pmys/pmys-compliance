import hmac
import os
from django.contrib.auth import get_user_model
from django.http import JsonResponse
from django.urls import set_script_prefix


class GatewayMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        path = request.path_info
        if path == "/health/":
            return self.get_response(request)
        expected = os.environ.get("PMYS_INTERNAL_TOKEN", "")
        supplied = request.headers.get("X-PMYS-Internal", "")
        if not expected or not hmac.compare_digest(expected, supplied):
            return JsonResponse({"error": "Trusted gateway required"}, status=403)
        request._dont_enforce_csrf_checks = True
        request.pmys_gateway = True
        request.pmys_admin = request.headers.get("X-PMYS-Administrator") == "1"
        if not path.startswith("/internal/"):
            username = request.headers.get("X-PMYS-User", "")
            if not username:
                return JsonResponse({"error": "User session required"}, status=401)
            user, created = get_user_model().objects.get_or_create(
                username="pmys_" + username[:145],
                defaults={"is_staff": False, "is_superuser": False, "is_active": True},
            )
            if created:
                user.set_unusable_password()
                user.save(update_fields=["password"])
            user.is_staff = user.is_superuser = False
            request.user = user
            request.pmys_username = username
        prefix = request.headers.get("X-Forwarded-Prefix", "/apps/" + os.environ["PMYS_MODULE_ID"])
        expected_prefixes = (
            "/apps/" + os.environ["PMYS_MODULE_ID"],
            "/api/modules/" + os.environ["PMYS_MODULE_ID"],
        )
        if prefix not in expected_prefixes:
            prefix = expected_prefixes[0]
        set_script_prefix(prefix + "/")
        response = self.get_response(request)
        location = response.get("Location")
        if (
            location
            and location.startswith("/")
            and not location.startswith(("/apps/", "/api/modules/", "//"))
        ):
            response["Location"] = prefix + location
        response["X-Frame-Options"] = "SAMEORIGIN"
        return response
