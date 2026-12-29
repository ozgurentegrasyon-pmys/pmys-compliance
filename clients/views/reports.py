import json
from hashlib import sha256

from django.contrib.auth.decorators import login_required
from django.db.models import Count, Max, Q
from django.http import HttpResponse, JsonResponse
from django.shortcuts import render
from django.utils import timezone
from django.utils.text import slugify
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET
from reportlab.lib.pagesizes import A4, landscape
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer

from ..models import Client, Notification, SystemLog, Violation
from ..pdf_reports import report_table, styles_for_report
from .logs import get_client_ip

REPORT_CATEGORIES = {"kvkk": ("with_kvkk", 1), "rekabet": ("with_rekabet", 2)}
RISK_LEVELS = ((70, "Kritik"), (50, "Yüksek"), (20, "Orta"), (0, "Düşük"))


FINDING_FIELDS = (
    "method",
    "risk_score",
    "law_category",
    "explanation",
    "scan_mode",
    "pii_type",
    "detected_at",
    "module_code",
)


def file_revision(findings):
    digest = sha256()
    for finding in findings:
        values = [finding.pk, *(getattr(finding, field) for field in FINDING_FIELDS)]
        digest.update(json.dumps(values, default=str, separators=(",", ":")).encode())
    return digest.hexdigest()


def risk_level(score):
    return next((label for threshold, label in RISK_LEVELS if score >= threshold), "Düşük")


def risk_counts(records):
    filters = {}
    upper = Q()
    for threshold, label in RISK_LEVELS:
        match = upper & Q(risk_score__gte=threshold) if threshold else upper
        filters[label] = Count("pk", filter=match)
        upper = Q(risk_score__lt=threshold)
    return records.aggregate(**filters)


def category_filter(module, prefix=""):
    if module not in REPORT_CATEGORIES:
        return Q()
    category, code = REPORT_CATEGORIES[module]
    field = prefix + "law_category"
    legacy = Q(**{field: ""}) | Q(**{field + "__isnull": True})
    return Q(**{field: category}) | (legacy & Q(**{prefix + "module_code": code}))


@login_required
@never_cache
@require_GET
def get_agent_files_api(request, client_id):
    module_type = request.GET.get("module", "all")
    if module_type != "all" and module_type not in REPORT_CATEGORIES:
        return JsonResponse({"error": "Geçersiz rapor modülü."}, status=400)
    if not Client.objects.filter(client_id=client_id).exists():
        return JsonResponse({"error": "Cihaz bulunamadı."}, status=404)
    query = Violation.objects.filter(client__client_id=client_id)
    query = query.filter(category_filter(module_type))
    files = (
        query.values("file_path")
        .annotate(v_count=Count("id"), max_score=Max("risk_score"), last_time=Max("detected_at"))
        .order_by("-last_time", "file_path")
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
@require_GET
def reports_page(request, module=None):
    module_type = module or request.GET.get("module", "kvkk")
    if module_type not in REPORT_CATEGORIES:
        return JsonResponse({"error": "Geçersiz rapor modülü."}, status=400)
    template_name = "reports-page.html" if module_type == "kvkk" else "reports-rekabet.html"
    category = category_filter(module_type, "violations__")
    agents = Client.objects.annotate(
        violation_count=Count("violations", filter=category),
        latest_finding=Max("violations__pk", filter=category),
    ).order_by("-violation_count", "hostname", "client_id")
    counts = risk_counts(Violation.objects.filter(category_filter(module_type)))
    context = {
        "agents": agents,
        "active_count": Client.objects.filter(
            is_active=True, module_code__in=(REPORT_CATEGORIES[module_type][1], 3)
        ).count(),
        "chart_labels": list(counts),
        "chart_counts": list(counts.values()),
        "total_violations": sum(counts.values()),
        "module_type": module_type,
        "module_name": "KVKK" if module_type == "kvkk" else "Rekabet",
    }
    return render(request, template_name, context)


@login_required
@never_cache
@require_GET
def generate_pdf_report(request):
    mode = request.GET.get("mode", "full")
    client_id = request.GET.get("client_id")
    file_path = request.GET.get("file_path")
    module_type = request.GET.get("module", "all")
    revision = request.GET.get("revision")
    if revision is not None and not file_path:
        return JsonResponse({"error": "Bulgu sürümü için dosya seçin."}, status=400)
    if mode not in {"full", "agents"} or module_type not in {"all", "kvkk", "rekabet"}:
        return JsonResponse({"error": "Rapor türü veya modül geçersiz."}, status=400)
    if client_id == "" or file_path == "" or (file_path and (mode == "agents" or not client_id)):
        return JsonResponse({"error": "Rapor kapsamı geçersiz."}, status=400)
    if client_id and not Client.objects.filter(client_id=client_id).exists():
        return JsonResponse({"error": "Cihaz bulunamadı."}, status=404)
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
        violations = violations.defer("raw_response").order_by("-detected_at", "-pk")
        if file_path:
            records = list(violations.filter(file_path=file_path))
            if not records:
                return JsonResponse({"error": "Bu dosyada artık bulgu yok."}, status=404)
            if revision is not None and file_revision(records) != revision:
                return JsonResponse(
                    {"error": "Dosyanın bulguları değişti. Ayrıntıları yenileyin."}, status=409
                )
        else:
            records = violations.iterator(chunk_size=500)
        headers = ["Tarih", "Ajan", "Dosya yolu", "Risk", "Bulgu ve açıklama"]
        rows = (
            (
                timezone.localtime(v.detected_at).strftime("%d.%m.%Y"),
                v.client.display_name,
                v.file_path,
                risk_level(v.risk_score),
                f"[{v.pii_type}] {v.explanation or ''}",
            )
            for v in records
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
        user=getattr(request, "pmys_username", request.user.username),
        ip_address=get_client_ip(request),
    )
    Notification.objects.create(message=f"{title} oluşturuldu{target}.")
    return response


@login_required
@never_cache
@require_GET
def violation_detail_api(request):
    client_id = request.GET.get("client_id")
    file_path = request.GET.get("file_path")
    if not client_id or not file_path:
        return JsonResponse({"error": "Cihaz kimliği ve dosya yolu gereklidir."}, status=400)
    module_type = request.GET.get("module", "all")
    if module_type != "all" and module_type not in REPORT_CATEGORIES:
        return JsonResponse({"error": "Geçersiz rapor modülü."}, status=400)
    client = Client.objects.filter(client_id=client_id).first()
    if client is None:
        return JsonResponse({"error": "Cihaz bulunamadı."}, status=404)
    SystemLog.objects.create(
        level="INFO",
        message=f"{client_id[:8]} cihazındaki {file_path[-40:]} dosyasının bulguları görüntülendi.",
        user=getattr(request, "pmys_username", request.user.username),
        ip_address=get_client_ip(request),
    )
    query = Violation.objects.filter(
        category_filter(module_type), client=client, file_path=file_path
    )
    records = list(query.order_by("-detected_at", "-pk").only(*FINDING_FIELDS))
    violations_list = [
        {field: getattr(record, field) for field in FINDING_FIELDS} for record in records
    ]
    for v in violations_list:
        v["risk_level"] = risk_level(v["risk_score"])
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
                "ip": client.ip_address,
                "mac": client.mac_address,
                "user": client.username,
                "id": client_id,
                "selected_module": module_type,
            },
            "violations": violations_list,
            "revision": file_revision(records),
        }
    )
