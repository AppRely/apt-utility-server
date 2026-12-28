from io import BytesIO

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from PIL import Image
from rest_framework import status

from src.files.models import File


def _make_png(name="upload.png"):
    buf = BytesIO()
    Image.new("RGB", (20, 20), color=(0, 128, 255)).save(buf, format="PNG")
    return SimpleUploadedFile(name, buf.getvalue(), content_type="image/png")


@pytest.mark.django_db
class TestFilesViews:
    def test_upload_valid_image_returns_201_and_sets_author(self, auth_client, tmp_media_root):
        res = auth_client.post("/api/v1/files/", {"file": _make_png()}, format="multipart")
        assert res.status_code == status.HTTP_201_CREATED
        file_obj = File.objects.get(pk=res.json()["id"])
        assert str(file_obj.author_id) == str(auth_client.user.id)
        file_obj.delete()

    def test_upload_without_file_returns_400(self, auth_client, tmp_media_root):
        res = auth_client.post("/api/v1/files/", {}, format="multipart")
        assert res.status_code == status.HTTP_400_BAD_REQUEST

    def test_anonymous_upload_returns_401_or_403(self, api_client, tmp_media_root):
        res = api_client.post("/api/v1/files/", {"file": _make_png()}, format="multipart")
        assert res.status_code in (status.HTTP_401_UNAUTHORIZED, status.HTTP_403_FORBIDDEN)
