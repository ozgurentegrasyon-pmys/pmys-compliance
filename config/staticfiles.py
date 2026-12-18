from functools import cached_property
from hashlib import sha256
from pathlib import Path

from django.conf import settings
from whitenoise.storage import CompressedStaticFilesStorage


class ComplianceStaticFilesStorage(CompressedStaticFilesStorage):
    @cached_property
    def versions(self):
        root = Path(settings.BASE_DIR) / "static"
        return {
            name: sha256((root / name).read_bytes()).hexdigest()[:16]
            for name in ("pmys-embed.css", "pmys-embed.js", "pmys-charts.js", "report-results.js")
        }

    def url(self, name):
        url = super().url(name)
        version = self.versions.get(name)
        return f"{url}?v={version}" if version else url
