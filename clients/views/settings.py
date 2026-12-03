from django.shortcuts import render, redirect
from django.contrib.auth import logout
from django.contrib.auth.models import User
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.views.decorators.cache import never_cache
from ..models import SystemLog


def get_client_ip(request):
    x_forwarded_for = request.META.get("HTTP_X_FORWARDED_FOR")
    if x_forwarded_for:
        return x_forwarded_for.split(",")[0]
    return request.META.get("REMOTE_ADDR")


@login_required
@never_cache
def settings_page(request):
    user = request.user
    if request.method == "POST":
        old_pass = request.POST.get("old_password")
        new_username = request.POST.get("username")
        new_pass = request.POST.get("password")
        confirm_pass = request.POST.get("confirm_password")
        if not user.check_password(old_pass):
            messages.error(request, "Mevcut şifreniz hatalı. Değişiklik yapılamadı.")
            SystemLog.objects.create(
                level="WARNING",
                message=f" Yetkisiz Ayar Değişikliği Denemesi: {user.username} (Hatalı Şifre)",
                user=user.username,
                ip_address=get_client_ip(request),
            )
            return redirect("settings-page")
        username_changed = False
        if new_username and new_username != user.username:
            if User.objects.filter(username=new_username).exists():
                messages.error(request, "Bu kullanıcı adı zaten sistemde kayıtlı.")
            else:
                old_username = user.username
                user.username = new_username
                username_changed = True
                SystemLog.objects.create(
                    level="ACTION",
                    message=f" Kullanıcı adı değiştirildi: {old_username} -> {new_username}",
                    user=new_username,
                    ip_address=get_client_ip(request),
                )
        if new_pass:
            if new_pass == confirm_pass:
                user.set_password(new_pass)
                user.save()
                SystemLog.objects.create(
                    level="ACTION",
                    message=f" Şifre güncellendi: {user.username}",
                    user=user.username,
                    ip_address=get_client_ip(request),
                )
                logout(request)
                return redirect("/login/?status=password_updated")
            else:
                messages.error(request, "Yeni şifreler birbiriyle eşleşmiyor.")
                return redirect("settings-page")
        user.save()
        if username_changed:
            messages.success(request, "Kullanıcı adı başarıyla güncellendi.")
        else:
            messages.info(request, "Profil bilgileriniz güncellendi.")
        return redirect("settings-page")
    return render(request, "settings-page.html", {"user": user})
