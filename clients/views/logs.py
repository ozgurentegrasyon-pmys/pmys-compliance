from ipaddress import ip_address

from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.http import HttpResponse, JsonResponse
from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET
from reportlab.lib.pagesizes import A4
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer

from ..models import SystemLog
from ..pdf_reports import report_table, styles_for_report


def get_client_ip(request):
    forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "").split(",")[0].strip()
    try:
        return str(ip_address(forwarded or request.META.get("REMOTE_ADDR")))
    except ValueError:
        return None


def log_snapshot(request):
    raw = request.GET.get("through")
    if raw is None:
        through = SystemLog.objects.order_by("-pk").values_list("pk", flat=True).first() or 0
    else:
        through = int(raw)
        if not 0 <= through < 2**63:
            raise ValueError
    logs = SystemLog.objects.filter(pk__lte=through).order_by("-created_at", "-pk")
    return logs, through


@login_required
@never_cache
@require_GET
def logs_page(request):
    try:
        logs, through = log_snapshot(request)
    except ValueError:
        return JsonResponse({"error": "Geçersiz günlük sınırı."}, status=400)
    total = logs.count()
    page = Paginator(logs[:150], 30).get_page(request.GET.get("page"))
    return render(
        request,
        "system-logs.html",
        {
            "page_obj": page,
            "through": str(through),
            "total_logs": min(total, 150),
            "archived_count": max(0, total - 150),
        },
    )


@login_required
@never_cache
@require_GET
def download_logs_pdf(request):
    try:
        count = int(request.GET.get("count", 30))
    except (ValueError, TypeError):
        count = 0
    if not 1 <= count <= 150:
        return JsonResponse({"error": "Kayıt sayısı 1 ile 150 arasında olmalıdır."}, status=400)
    try:
        records, _ = log_snapshot(request)
    except ValueError:
        return JsonResponse({"error": "Geçersiz günlük sınırı."}, status=400)
    logs = list(records[:count])
    response = HttpResponse(content_type="application/pdf")
    response["Content-Disposition"] = f'attachment; filename="Sistem_Log_Raporu_{len(logs)}.pdf"'
    doc = SimpleDocTemplate(
        response, pagesize=A4, rightMargin=30, leftMargin=30, topMargin=30, bottomMargin=18
    )
    styles = styles_for_report()
    elements = [
        Paragraph("Sistem günlüğü raporu", styles["Title"]),
        Paragraph(f"Rapor tarihi: {timezone.localtime():%d.%m.%Y %H:%M}", styles["Normal"]),
        Spacer(1, 15),
    ]
    if logs:
        rows = (
            (
                timezone.localtime(log.created_at).strftime("%d.%m.%Y %H:%M:%S"),
                log.get_level_display(),
                log.user or "Sistem",
                log.ip_address,
                log.message,
            )
            for log in logs
        )
        headers = ["Tarih ve saat", "Seviye", "Kullanıcı", "IP adresi", "İşlem ve açıklama"]
        elements.append(report_table(headers, rows, [74, 64, 73, 84, 218]))
    else:
        elements.append(Paragraph("Henüz sistem kaydı yok.", styles["Normal"]))
    doc.build(elements)
    SystemLog.objects.create(
        level="ACTION",
        message=f"Sistem günlüğünden {len(logs)} kayıt PDF olarak indirildi.",
        user=getattr(request, "pmys_username", request.user.username),
        ip_address=get_client_ip(request),
    )
    return response
