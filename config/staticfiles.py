from functools import cached_property
from hashlib import sha256
from pathlib import Path

from django.conf import settings
from whitenoise.storage import CompressedStaticFilesStorage


class ComplianceStaticFilesStorage(CompressedStaticFilesStorage):
    @cached_property
    def embed_css_version(self):
        stylesheet = Path(settings.BASE_DIR) / "static" / "pmys-embed.css"
        return sha256(stylesheet.read_bytes()).hexdigest()[:16]

    def url(self, name):
        url = super().url(name)
        if name == "pmys-embed.css":
            return f"{url}?v={self.embed_css_version}"
        return url
