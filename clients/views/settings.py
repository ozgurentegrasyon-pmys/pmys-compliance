from django.contrib import messages
from django.contrib.auth import get_user_model, logout
from django.contrib.auth.decorators import login_required
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from ..models import SystemLog
from .logs import get_client_ip


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
def settings_page(request):
    user = request.user
    managed = getattr(request, "pmys_gateway", False) or not user.has_usable_password()
    if request.method == "GET":
        return render(
            request,
            "settings-page.html",
            {
                "user": user,
                "managed": managed,
                "account_name": getattr(request, "pmys_username", user.username),
            },
        )
    if managed:
        return JsonResponse({"error": "Bu hesabı PMYS yönetiyor."}, status=403)
    ip = get_client_ip(request)
    if not user.check_password(request.POST.get("old_password", "")):
        messages.error(request, "Mevcut parola hatalı.")
        SystemLog.objects.create(
            level="WARNING",
            message="Hesap bilgileri değiştirilemedi. Mevcut parola hatalı.",
            user=user.username,
            ip_address=ip,
        )
        return redirect("settings-page")
    users = get_user_model()
    username = users.normalize_username(request.POST.get("username", user.username).strip())
    password = request.POST.get("password", "")
    if password != request.POST.get("confirm_password", ""):
        messages.error(request, "Yeni parolalar eşleşmiyor.")
        return redirect("settings-page")
    try:
        users._meta.get_field("username").clean(username, user)
    except ValidationError:
        messages.error(request, "Geçerli bir kullanıcı adı girin.")
        return redirect("settings-page")
    if users.objects.exclude(pk=user.pk).filter(username=username).exists():
        messages.error(request, "Bu kullanıcı adı kullanımda.")
        return redirect("settings-page")
    if password:
        try:
            validate_password(password, users(username=username, email=user.email))
        except ValidationError:
            messages.error(request, "Daha uzun ve tahmin edilmesi zor bir parola seçin.")
            return redirect("settings-page")
    if username == user.username and not password:
        messages.info(request, "Hesap bilgileri değişmedi.")
        return redirect("settings-page")
    try:
        with transaction.atomic():
            current = users.objects.select_for_update().get(pk=user.pk)
            if current.password != user.password or current.username != user.username:
                messages.error(request, "Hesap bilgileri değişti. Sayfayı yenileyin.")
                return redirect("settings-page")
            if username != current.username:
                SystemLog.objects.create(
                    level="ACTION",
                    message=f"{current.username} kullanıcısının adı {username} olarak değiştirildi.",
                    user=username,
                    ip_address=ip,
                )
                current.username = username
            if password:
                current.set_password(password)
                SystemLog.objects.create(
                    level="ACTION", message="Parola değiştirildi.", user=username, ip_address=ip
                )
            current.save(update_fields=["username", "password"])
    except IntegrityError:
        messages.error(request, "Hesap bilgileri kaydedilemedi. Kullanıcı adını kontrol edin.")
        return redirect("settings-page")
    if password:
        logout(request)
        return redirect("/login/?status=password_updated")
    messages.success(request, "Kullanıcı adı güncellendi.")
    return redirect("settings-page")
