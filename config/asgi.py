import os

from channels.routing import ProtocolTypeRouter, URLRouter
from django.core.asgi import get_asgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")


def build_application():
    http_application = get_asgi_application()
    from clients.routing import websocket_urlpatterns

    return ProtocolTypeRouter(
        {"http": http_application, "websocket": URLRouter(websocket_urlpatterns)}
    )


application = build_application()
