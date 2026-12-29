from datetime import timedelta

from django.contrib.auth.decorators import login_required
from django.db.models import Count, Q
from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.cache import never_cache

from ..models import Client, IntegrityViolation, Violation
from .reports import category_filter, risk_counts


@login_required(login_url="login-page")
@never_cache
def dashboard_view(request, **kwargs):
    last_24h = timezone.now() - timedelta(hours=24)
    total_clients = Client.objects.count()
    integrity = IntegrityViolation.objects.aggregate(
        checked=Count("client", distinct=True),
        unresolved=Count("client", filter=Q(is_resolved=False), distinct=True),
    )
    unchecked = max(0, total_clients - integrity["checked"])
    if integrity["unresolved"]:
        integrity_status = "danger"
    elif not total_clients or unchecked:
        integrity_status = "pending"
    else:
        integrity_status = "success"
    stats = Violation.objects.aggregate(
        kvkk_count=Count("pk", filter=category_filter("kvkk")),
        rekabet_count=Count("pk", filter=category_filter("rekabet")),
        total_violations=Count("pk"),
        recent=Count("pk", filter=Q(detected_at__gte=last_24h)),
    )
    stats["online_clients"] = Client.objects.filter(
        last_request_time__gt=Client.online_cutoff()
    ).count()
    agents = Client.objects.annotate(violation_count=Count("violations")).order_by(
        "hostname", "client_id"
    )
    distribution = list(
        Violation.objects.values("pii_type")
        .annotate(count=Count("id"))
        .order_by("-count", "pii_type")[:5]
    )
    remaining = stats["total_violations"] - sum(item["count"] for item in distribution)
    if remaining > 0:
        distribution.append({"pii_type": "Diğer", "count": remaining})
    top_violators = list(
        agents.filter(violation_count__gt=0).order_by("-violation_count", "pk")[:10]
    )
    risk_stats = risk_counts(Violation.objects.all())
    context = {
        "total_clients_count": total_clients,
        "scanned_clients_count": Client.objects.filter(last_scan__gte=last_24h).count(),
        "recent_violations_count": stats["recent"],
        "stats": stats,
        "agents": agents,
        "top_violators": top_violators,
        "charts": {
            "riskPolarChart": [[r["pii_type"], r["count"]] for r in distribution],
            "topViolatorsChart": [[a.display_name, a.violation_count] for a in top_violators],
            "riskDensityChart": list(risk_stats.items()),
        },
        "risk_distribution": distribution,
        "risk_stats": risk_stats,
        "recent_logs": Client.objects.filter(last_scan__isnull=False).order_by("-last_scan", "pk")[
            :5
        ],
        "recent_detailed_violations": Violation.objects.select_related("client").order_by(
            "-detected_at", "-pk"
        )[:5],
        "integrity_count": integrity["unresolved"],
        "unchecked_count": unchecked,
        "integrity_status": integrity_status,
    }
    return render(request, "reports-consolidated.html", context)
