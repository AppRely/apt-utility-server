from types import SimpleNamespace

from django.test import RequestFactory

from src.common.serializers import ThumbnailerJSONSerializer, get_url


class TestCommonSerializers:
    def test_thumbnailer_serializer_returns_none_for_empty_instance(self):
        serializer = ThumbnailerJSONSerializer(alias_target="default")
        assert serializer.to_representation(None) is None

    def test_get_url_returns_original_url_when_alias_is_none(self):
        req = RequestFactory().get("/")
        instance = SimpleNamespace(url="/media/sample.png")
        assert get_url(req, instance, {}, alias=None).endswith("/media/sample.png")
