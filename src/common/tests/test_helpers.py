from django.test import override_settings

from src.common.helpers import build_absolute_uri


class TestCommonHelpers:
    def test_build_absolute_uri_prefixes_site_url(self):
        with override_settings(SITE_URL="https://apt.example.com"):
            assert build_absolute_uri("/reset/123") == "https://apt.example.com/reset/123"
