from django.utils import timezone
from django.shortcuts import render
from django.core.paginator import Paginator
from django.http import HttpResponse, JsonResponse
from ..models import SystemLog
from django.contrib.auth.decorators import login_required
from django.views.decorators.cache import never_cache
from reportlab.lib.pagesizes import A4
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer
from ..pdf_reports import report_table, styles_for_report


def get_client_ip(request):
    x_forwarded_for = request.META.get("HTTP_X_FORWARDED_FOR")
    if x_forwarded_for:
        return x_forwarded_for.split(",")[0]
    return request.META.get("REMOTE_ADDR")


@login_required
@never_cache
def logs_page(request):
    all_logs = SystemLog.objects.all().order_by("-created_at")[:150]
    total_count = SystemLog.objects.count()
    archived_count = max(0, total_count - 150)
    paginator = Paginator(all_logs, 30)
    page_number = request.GET.get("page")
    page_obj = paginator.get_page(page_number)
    context = {
        "page_obj": page_obj,
        "total_logs": all_logs.count(),
        "archived_count": archived_count,
    }
    return render(request, "system-logs.html", context)


@login_required
@never_cache
def download_logs_pdf(request):
    try:
        count = int(request.GET.get("count", 30))
    except (ValueError, TypeError):
        count = 0
    if not 1 <= count <= 150:
        return JsonResponse({"error": "Kayıt sayısı 1 ile 150 arasında olmalıdır."}, status=400)
    logs = SystemLog.objects.all().order_by("-created_at")[:count]
    response = HttpResponse(content_type="application/pdf")
    response["Content-Disposition"] = f'attachment; filename="Sistem_Log_Raporu_{count}.pdf"'
    doc = SimpleDocTemplate(
        response, pagesize=A4, rightMargin=30, leftMargin=30, topMargin=30, bottomMargin=18
    )
    elements = []
    styles = styles_for_report()
    elements.append(Paragraph("Sistem günlüğü raporu", styles["Title"]))
    elements.append(
        Paragraph(f"Rapor tarihi: {timezone.localtime():%d.%m.%Y %H:%M}", styles["Normal"])
    )
    elements.append(Spacer(1, 15))
    headers = ["Tarih", "Seviye", "Kullanıcı", "İşlem ve açıklama"]
    rows = (
        (
            timezone.localtime(log.created_at).strftime("%d.%m.%Y %H:%M"),
            log.level,
            log.user or "Sistem",
            log.message,
        )
        for log in logs
    )
    elements.append(report_table(headers, rows, [95, 60, 85, 270]))
    doc.build(elements)
    SystemLog.objects.create(
        level="ACTION",
        message=f"Son {count} kayıt için sistem günlüğü raporu indirildi.",
        user=request.user.username,
        ip_address=get_client_ip(request),
    )
    return response
