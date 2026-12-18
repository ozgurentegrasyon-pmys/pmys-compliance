from django import template

register = template.Library()

STATUS_LABELS = {
    "idle": "Beklemede",
    "ready": "Hazır",
    "pending": "Sırada",
    "running": "İşlem sürüyor",
    "scanning": "Tarama sürüyor",
    "cancelling": "İptal onayı bekleniyor",
    "finishing": "Sonuç bekleniyor",
    "cancelled": "İptal edildi",
    "canceled": "İptal edildi",
    "failed": "Başarısız",
    "completed": "Tamamlandı",
    "partial": "Kısmen tamamlandı",
}

MODE_LABELS = {"basic": "Temel", "advanced": "Gelişmiş", "hybrid": "Karma"}


@register.filter
def agent_status(value):
    return STATUS_LABELS.get(str(value).lower(), value or "Bilinmiyor")


@register.filter
def agent_mode(value):
    return MODE_LABELS.get(str(value).lower(), value or "Bilinmiyor")
