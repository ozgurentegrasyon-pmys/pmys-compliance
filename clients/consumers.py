import os
import hmac
from channels.generic.websocket import AsyncJsonWebsocketConsumer


class NotificationConsumer(AsyncJsonWebsocketConsumer):
    async def connect(self):
        headers = dict(self.scope.get("headers", []))
        expected = os.environ.get("PMYS_INTERNAL_TOKEN", "")
        supplied = headers.get(b"x-pmys-internal", b"").decode()
        if (
            not expected
            or not hmac.compare_digest(expected, supplied)
            or not headers.get(b"x-pmys-user")
        ):
            await self.close(code=4403)
            return
        await self.channel_layer.group_add("notifications", self.channel_name)
        await self.accept()

    async def disconnect(self, close_code):
        await self.channel_layer.group_discard("notifications", self.channel_name)

    async def notify(self, event):
        print(f"[CONSUMER] Got event: {event}")
        await self.send_json(
            {
                "id": event.get("id"),
                "message": event.get("message"),
                "created_at": event.get("created_at"),
                "viewed": event.get("viewed"),
            }
        )
