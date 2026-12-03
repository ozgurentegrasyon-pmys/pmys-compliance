import hmac
import os
import re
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
        if not path.startswith("/internal/"):
            username = request.headers.get("X-PMYS-User", "")
            if not username:
                return JsonResponse({"error": "User session required"}, status=401)
            user, created = get_user_model().objects.get_or_create(
                username="pmys_" + username[:145],
                defaults={"is_staff": True, "is_superuser": True, "is_active": True},
            )
            if created:
                user.set_unusable_password()
                user.save(update_fields=["password"])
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
        mime = response.get("Content-Type", "")
        if not response.streaming and ("text/html" in mime or "javascript" in mime):
            text = response.content.decode(response.charset or "utf-8")
            routes = "tehdit_analiz|butunluk-ihlal-analiz|add-todo|delete-todo|update-todo|static|api|pending|forum_auth_yetki|devices|bilgi|log_yonetimi|suggestions|network-scan|device-posturing|posture|dashboard|todo|threats|integrity|lock|profile|settings|notifications|notifications-list|reports|competition|reports-consolidated|generate-pdf|violation-detail|agent-files-api|update-client-scan|delete-client|client-info|clients|logs|how-it-works|ws|login|logout"
            text = re.sub(
                r"""(["'`])/(?=(?:""" + routes + r""")(?:/|[?"'`]))""",
                lambda match: match[1] + prefix + "/",
                text,
            )
            text = re.sub(
                r"""(href|action)=(["'])/\2""",
                lambda match: match[1] + "=" + match[2] + prefix + "/" + match[2],
                text,
            )
            response.content = text.encode(response.charset or "utf-8")
            response["Content-Length"] = str(len(response.content))
        response["X-Frame-Options"] = "SAMEORIGIN"
        return response
