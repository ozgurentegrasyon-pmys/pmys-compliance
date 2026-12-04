import json
from django.shortcuts import render
from django.utils import timezone
from django.contrib.auth.decorators import login_required
from django.db.models import Count, Q
from datetime import timedelta
from ..models import Client, Violation, IntegrityViolation
from django.views.decorators.cache import never_cache


@login_required(login_url="login-page")
@never_cache
def dashboard_view(request, **kwargs):
    now = timezone.now()
    last_24h = now - timedelta(hours=24)
    total_clients_count = Client.objects.count()
    unresolved_integrity_count = (
        IntegrityViolation.objects.filter(is_resolved=False).values("client").distinct().count()
    )
    integrity_status = "danger" if unresolved_integrity_count > 0 else "success"
    scanned_clients_count = Client.objects.filter(last_scan__gte=last_24h).count()
    recent_violations_count = Violation.objects.filter(detected_at__gte=last_24h).count()
    stats = {
        "kvkk_count": Violation.objects.filter(
            Q(law_category="with_kvkk") | Q(module_code=1)
        ).count(),
        "rekabet_count": Violation.objects.filter(
            Q(law_category="with_rekabet") | Q(module_code=2)
        ).count(),
        "total_violations": Violation.objects.count(),
        "online_clients": Client.objects.filter(last_request_time__gt=Client.online_cutoff(now)).count(),
    }
    top_risky_agents = Client.objects.annotate(v_count=Count("violations")).order_by("-v_count")[:5]
    device_names = [a.display_name for a in top_risky_agents]
    device_counts = [a.v_count for a in top_risky_agents]
    recent_violations_list = Violation.objects.select_related("client").order_by("-detected_at")[:3]
    top_violators = (
        Client.objects.annotate(violation_count=Count("violations"))
        .filter(violation_count__gt=0)
        .order_by("-violation_count")[:10]
    )
    risk_distribution = (
        Violation.objects.values("pii_type").annotate(count=Count("id")).order_by("-count")[:5]
    )
    recent_logs = Client.objects.filter(last_scan__isnull=False).order_by("-last_scan")[:5]
    recent_detailed_violations = Violation.objects.select_related("client").order_by(
        "-detected_at"
    )[:5]
    risk_stats = {
        "Kritik": Violation.objects.filter(risk_score__gte=70).count(),
        "Yuksek": Violation.objects.filter(risk_score__gte=50, risk_score__lt=70).count(),
        "Orta": Violation.objects.filter(risk_score__gte=20, risk_score__lt=50).count(),
        "Dusuk": Violation.objects.filter(risk_score__lt=20).count(),
    }
    context = {
        "total_clients_count": total_clients_count,
        "scanned_clients_count": scanned_clients_count,
        "recent_violations_count": recent_violations_count,
        "stats": stats,
        "agents": Client.objects.all(),
        "device_names": json.dumps(device_names),
        "device_counts": json.dumps(device_counts),
        "recent_violations_list": recent_violations_list,
        "top_violators": top_violators,
        "risk_distribution": risk_distribution,
        "risk_stats": risk_stats,
        "risk_labels": json.dumps(list(risk_stats.keys())),
        "risk_counts": json.dumps(list(risk_stats.values())),
        "recent_logs": recent_logs,
        "recent_detailed_violations": recent_detailed_violations,
        "integrity_count": unresolved_integrity_count,
        "integrity_status": integrity_status,
    }
    return render(request, "reports-consolidated.html", context)
