from django.shortcuts import render
from django.http import JsonResponse, HttpResponse
from django.utils import timezone
from django.db.models import Count, Max, Q
from ..models import Client, Violation, Notification, SystemLog
from reportlab.lib.pagesizes import A4, landscape
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer
from django.utils.text import slugify
from ..pdf_reports import report_table, styles_for_report
from django.views.decorators.cache import never_cache
from django.contrib.auth.decorators import login_required


def get_client_ip(request):
    x_forwarded_for = request.META.get("HTTP_X_FORWARDED_FOR")
    if x_forwarded_for:
        return x_forwarded_for.split(",")[0]
    return request.META.get("REMOTE_ADDR")


REPORT_CATEGORIES = {"kvkk": ("with_kvkk", 1), "rekabet": ("with_rekabet", 2)}


def category_filter(module, prefix=""):
    if module not in REPORT_CATEGORIES:
        return Q()
    category, code = REPORT_CATEGORIES[module]
    field = prefix + "law_category"
    legacy = Q(**{field: ""}) | Q(**{field + "__isnull": True})
    return Q(**{field: category}) | (legacy & Q(**{prefix + "module_code": code}))


@login_required
@never_cache
def get_agent_files_api(request, client_id):
    module_type = request.GET.get("module", "all")
    query = Violation.objects.filter(client__client_id=client_id)
    query = query.filter(category_filter(module_type))
    files = (
        query.values("file_path")
        .annotate(v_count=Count("id"), max_score=Max("risk_score"), last_time=Max("detected_at"))
        .order_by("-last_time")
    )
    results = []
    for f in files:
        results.append(
            {
                "file_path": f["file_path"],
                "v_count": f["v_count"],
                "risk_score": f["max_score"],
                "last_detected": timezone.localtime(f["last_time"]).strftime("%d.%m.%Y %H:%M:%S")
                if f["last_time"]
                else "N/A",
                "law_category": REPORT_CATEGORIES[module_type][0]
                if module_type in REPORT_CATEGORIES
                else None,
            }
        )
    return JsonResponse(results, safe=False)


@login_required
@never_cache
def reports_page(request, module=None):
    module_type = module or request.GET.get("module", "overview")
    v_stat_filter = category_filter(module_type)
    violation_filter = category_filter(module_type, "violations__")
    template_name = {"kvkk": "reports-page.html", "rekabet": "reports-rekabet.html"}.get(
        module_type, "reports-consolidated.html"
    )
    agents = Client.objects.annotate(
        violation_count=Count("violations", filter=violation_filter, distinct=True)
    ).order_by("-violation_count")
    filtered_qs = Violation.objects.filter(v_stat_filter)
    stats_data = {
        "Kritik": filtered_qs.filter(risk_score__gte=70).count(),
        "Yüksek": filtered_qs.filter(risk_score__gte=50, risk_score__lt=70).count(),
        "Orta": filtered_qs.filter(risk_score__gte=20, risk_score__lt=50).count(),
        "Düşük": filtered_qs.filter(risk_score__lt=20).count(),
    }
    context = {
        "agents": agents,
        "chart_labels": list(stats_data.keys()),
        "chart_counts": list(stats_data.values()),
        "total_violations": filtered_qs.count(),
        "module_type": module_type,
        "stats": {
            "kvkk_count": Violation.objects.filter(category_filter("kvkk")).count(),
            "rekabet_count": Violation.objects.filter(category_filter("rekabet")).count(),
        },
    }
    return render(request, template_name, context)


@login_required
@never_cache
def generate_pdf_report(request):
    mode = request.GET.get("mode", "full")
    client_id = request.GET.get("client_id")
    file_path = request.GET.get("file_path")
    module_type = request.GET.get("module", "all")
    if mode not in {"full", "agents"} or module_type not in {"all", "kvkk", "rekabet"}:
        return JsonResponse({"error": "Rapor türü veya modül geçersiz."}, status=400)
    category = {"all": "Uyum", "kvkk": "KVKK", "rekabet": "Rekabet"}[module_type]
    title = f"{category} denetim raporu"
    if mode == "agents":
        title = f"{category} cihaz envanteri"
        clients = Client.objects.annotate(
            findings=Count("violations", filter=category_filter(module_type, "violations__"))
        )
        if client_id:
            clients = clients.filter(client_id=client_id)
        headers = ["Cihaz", "Kullanıcı", "IP adresi", "MAC adresi", "Bulgu sayısı"]
        rows = (
            (c.display_name, c.username, c.ip_address, c.mac_address, c.findings)
            for c in clients.order_by("hostname", "client_id")
        )
        widths = [190, 140, 110, 130, 90]
    else:
        violations = Violation.objects.select_related("client").filter(category_filter(module_type))
        if client_id:
            violations = violations.filter(client__client_id=client_id)
        if file_path:
            violations = violations.filter(file_path=file_path)
        headers = ["Tarih", "Ajan", "Dosya yolu", "Risk", "Bulgu ve açıklama"]
        rows = (
            (
                timezone.localtime(v.detected_at).strftime("%d.%m.%Y"),
                v.client.display_name,
                v.file_path,
                v.risk_level,
                f"[{v.pii_type}] {v.explanation or ''}",
            )
            for v in violations.order_by("-detected_at", "-pk").iterator(chunk_size=500)
        )
        widths = [62, 103, 150, 60, 290]
    response = HttpResponse(content_type="application/pdf")
    suffix = slugify(client_id[:8]) if client_id else mode
    response["Content-Disposition"] = f'attachment; filename="{category}_Raporu_{suffix}.pdf"'
    doc = SimpleDocTemplate(response, pagesize=landscape(A4))
    elements = [
        Paragraph(title, styles_for_report()["Title"]),
        Spacer(1, 12),
        report_table(headers, rows, widths),
    ]
    doc.build(elements)
    target = f" (ajan: {client_id[:8]})" if client_id else ""
    SystemLog.objects.create(
        level="ACTION",
        message=f"{title} indirildi{target}.",
        user=request.user.username,
        ip_address=get_client_ip(request),
    )
    Notification.objects.create(message=f"{title} oluşturuldu{target}.")
    return response


@login_required
@never_cache
def violation_detail_api(request):
    client_id = request.GET.get("client_id")
    file_path = request.GET.get("file_path")
    if not client_id or not file_path:
        return JsonResponse({"error": "Cihaz kimliği ve dosya yolu gereklidir."}, status=400)
    module_type = request.GET.get("module", "all")
    client = Client.objects.filter(client_id=client_id).first()
    if client is None:
        return JsonResponse({"error": "Cihaz bulunamadı."}, status=404)
    SystemLog.objects.create(
        level="INFO",
        message=f"{client_id[:8]} cihazındaki {file_path[-40:]} dosyasının bulguları görüntülendi.",
        user=request.user.username,
        ip_address=get_client_ip(request),
    )
    query = Violation.objects.filter(
        category_filter(module_type), client=client, file_path=file_path
    )
    details = query.values(
        "method",
        "risk_level",
        "risk_score",
        "law_category",
        "explanation",
        "raw_response",
        "scan_mode",
        "pii_type",
        "detected_at",
        "module_code",
    )
    violations_list = list(details)
    for v in violations_list:
        v["module_label"] = {"with_kvkk": "KVKK", "with_rekabet": "REKABET"}.get(
            v["law_category"]
        ) or {1: "KVKK", 2: "REKABET"}.get(v["module_code"], "Bilinmiyor")
        if v["detected_at"]:
            v["detected_at"] = timezone.localtime(v["detected_at"]).strftime("%d.%m.%Y %H:%M:%S")
        else:
            v["detected_at"] = "Bilinmiyor"
    return JsonResponse(
        {
            "client_info": {
                "ip": client.ip_address if client else "N/A",
                "mac": client.mac_address if client else "N/A",
                "user": client.username if client else "N/A",
                "id": client_id,
                "selected_module": module_type,
                "debug_count": len(violations_list),
            },
            "violations": violations_list,
        }
    )
