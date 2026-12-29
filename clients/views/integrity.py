import logging
import re
from datetime import datetime

from django.contrib.auth.decorators import login_required
from django.db import DatabaseError, transaction
from django.db.models import OuterRef, Prefetch, Q, Subquery
from django.http import JsonResponse
from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST

from pmys_integration.common import body
from ..models import Client, IntegrityViolation, Notification, SystemLog
from .logs import get_client_ip


@login_required
@never_cache
@require_GET
def integrity_page(request):
    events = IntegrityViolation.objects.order_by("-detected_at", "-pk")
    latest = events.filter(client_id=OuterRef("client_id")).values("pk")[:1]
    visible = events.filter(Q(is_resolved=False) | Q(pk=Subquery(latest)))
    clients = Client.objects.order_by("hostname", "client_id").prefetch_related(
        Prefetch("integrity_violations", queryset=visible, to_attr="changes")
    )
    rows = [(client, event) for client in clients for event in client.changes or [None]]
    return render(
        request,
        "reports-integrity.html",
        {
            "rows": rows,
            "total_count": len(clients),
            "issue_count": sum(1 for _, event in rows if event and not event.is_resolved),
            "module_type": "integrity",
        },
    )


def approval_error(message, status):
    return JsonResponse({"success": False, "message": message}, status=status)


@login_required
@never_cache
@require_POST
def resolve_integrity_api(request):
    try:
        data = body(request)
        if not re.fullmatch(r"[1-9][0-9]{0,18}", str(data.get("id"))):
            raise ValueError
        event_id = int(data["id"])
        detected_at = datetime.fromisoformat(data["detected_at"])
        digest = data["hash"]
        if (
            event_id >= 2**63
            or not timezone.is_aware(detected_at)
            or not isinstance(digest, str)
            or not digest
        ):
            raise ValueError
    except (ValueError, TypeError, KeyError):
        return approval_error("Onay bilgileri eksik veya geçersiz. Listeyi yenileyin.", 400)
    try:
        with transaction.atomic():
            event = IntegrityViolation.objects.select_for_update().get(pk=event_id)
            if event.new_hash != digest or event.detected_at != detected_at:
                return approval_error(
                    "Bütünlük kaydı değişti. Listeyi yenileyip yeni değeri inceleyin.", 409
                )
            if not event.is_resolved:
                event.is_resolved = True
                event.save(update_fields=["is_resolved"])
                name = event.client.display_name
                username = getattr(request, "pmys_username", request.user.username)
                SystemLog.objects.create(
                    level="ACTION",
                    message=f"{name} cihazındaki bütünlük değişikliği onaylandı (kayıt {event.pk}).",
                    user=username,
                    ip_address=get_client_ip(request),
                )
                Notification.objects.create(
                    message=f"{name} cihazındaki bütünlük değişikliği onaylandı."
                )
    except IntegrityViolation.DoesNotExist:
        return approval_error("Bütünlük kaydı bulunamadı. Listeyi yenileyin.", 404)
    except DatabaseError:
        logging.getLogger(__name__).exception("Bütünlük onayı kaydedilemedi.")
        return approval_error("Onay kaydedilemedi. Yeniden deneyin.", 503)
    return JsonResponse({"success": True, "message": "Bütünlük değişikliği onaylandı."})
