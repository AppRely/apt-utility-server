from io import BytesIO

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from PIL import Image

from src.files.models import File
from src.users.tests.factories import UserFactory


def _make_png(name="tiny.png"):
    buf = BytesIO()
    Image.new("RGB", (20, 20), color=(255, 0, 0)).save(buf, format="PNG")
    return SimpleUploadedFile(name, buf.getvalue(), content_type="image/png")


@pytest.mark.django_db
class TestFileModelSignals:
    def test_create_generates_thumbnail_and_delete_removes_files(self, tmp_media_root):
        user = UserFactory()
        file_obj = File.objects.create(file=_make_png(), author=user)
        assert bool(file_obj.thumbnail.name) is True

        file_path = file_obj.file.path
        thumb_path = file_obj.thumbnail.path
        file_obj.delete()
        assert not File.objects.filter(pk=file_obj.pk).exists()
        assert not (tmp_media_root / file_path).exists()
        assert not (tmp_media_root / thumb_path).exists()

    def test_update_does_not_regenerate_thumbnail(self, tmp_media_root):
        user = UserFactory()
        file_obj = File.objects.create(file=_make_png("update.png"), author=user)
        original_thumb = file_obj.thumbnail.name

        file_obj.save()
        file_obj.refresh_from_db()
        assert file_obj.thumbnail.name == original_thumb
        file_obj.delete()
