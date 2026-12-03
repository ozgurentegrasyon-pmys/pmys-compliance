from django.urls import path
from . import views

urlpatterns = [
    path("agent/heartbeat", views.heartbeat),
    path("agent/result", views.result),
    path("summary", views.summary),
]
