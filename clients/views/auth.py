from django.shortcuts import render, redirect
from django.contrib.auth import authenticate, login, logout
from ..models import SystemLog
from django.views.decorators.cache import never_cache


def get_client_ip(request):
    x_forwarded_for = request.META.get("HTTP_X_FORWARDED_FOR")
    if x_forwarded_for:
        return x_forwarded_for.split(",")[0]
    return request.META.get("REMOTE_ADDR")


@never_cache
def login_page(request):
    if request.user.is_authenticated:
        return redirect("/")
    next_url = request.GET.get("next", "/")
    if request.method == "POST":
        username = request.POST.get("username")
        password = request.POST.get("password")
        user = authenticate(request, username=username, password=password)
        ip = request.META.get("HTTP_X_FORWARDED_FOR", request.META.get("REMOTE_ADDR"))
        if user:
            login(request, user)
            SystemLog.objects.create(
                level="ACTION",
                message=f" Kullanıcı Girişi: '{username}' sisteme başarıyla giriş yaptı.",
                user=username,
                ip_address=ip,
            )
            return redirect(next_url)
        else:
            SystemLog.objects.create(
                level="WARNING",
                message=f" Hatalı Giriş Denemesi: '{username}' kullanıcı adı ile başarısız oturum açma isteği.",
                user=username,
                ip_address=ip,
            )
            return render(
                request, "login-page.html", {"error_message": "Kullanıcı adı veya parola hatalı."}
            )
    else:
        return render(request, "login-page.html")


@never_cache
def logout_view(request):
    if request.user.is_authenticated:
        username = request.user.username
        ip = get_client_ip(request)
        SystemLog.objects.create(
            level="INFO",
            message=f" Oturum Kapatıldı: '{username}' sistemden çıkış yaptı.",
            user=username,
            ip_address=ip,
        )
        logout(request)
    return redirect("/login/")
