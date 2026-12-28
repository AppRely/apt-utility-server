from types import SimpleNamespace
from unittest.mock import MagicMock

import numpy as np
import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import RequestFactory
from rest_framework.test import APIRequestFactory

from src.video.TrkFile import Trk
from src.video.models import FrameObject, Project
from src.video.services.confusion_store_service import ConfusionStoreService
from src.video.services.frame_object_bulk_insert_service import FrameObjectBulkInsertService
from src.video.services.object_linking_suggestion_service import ObjectLinkingService
from src.video.services.project_deletion_service import ProjectDeletionService
from src.video.services.project_file_storage_service import ProjectFileStorageService
from src.video.services.project_upload_service import ProjectUploadService
from src.video.tests.factories import ProjectFactory, VideoFrameFactory, make_tracklet_trk


class TestProjectFileStorageService:
    def test_get_video_fps_handles_fraction_float_and_error(self, monkeypatch):
        responses = iter(
            [
                SimpleNamespace(stdout="60000/1001\n"),
                SimpleNamespace(stdout="24.0\n"),
                RuntimeError("ffprobe failed"),
            ]
        )

        def fake_run(*args, **kwargs):
            nxt = next(responses)
            if isinstance(nxt, Exception):
                raise nxt
            return nxt

        monkeypatch.setattr(
            "src.video.services.project_file_storage_service.subprocess.run",
            fake_run,
        )
        assert ProjectFileStorageService.get_video_fps("a.mp4") == 59
        assert ProjectFileStorageService.get_video_fps("b.mp4") == 24
        assert ProjectFileStorageService.get_video_fps("c.mp4") == 30

    def test_save_stores_compatible_mp4_and_extracts_metadata(self, tmp_media_root, monkeypatch):
        ffprobe_compat = SimpleNamespace(
            stdout='{"streams": [{"codec_name": "h264", "pix_fmt": "yuv420p"}]}'
        )
        ffprobe_meta = SimpleNamespace(
            stdout='{"streams": [{"width": 1280, "height": 720, "r_frame_rate": "30/1", "duration": "10.0", "nb_frames": "300"}]}'
        )
        responses = iter([ffprobe_compat, ffprobe_meta])
        monkeypatch.setattr(
            "src.video.services.project_file_storage_service.subprocess.run",
            lambda *args, **kwargs: next(responses),
        )
        video_file = SimpleUploadedFile("clip.mp4", b"fake-mp4-bytes")
        trk_file = SimpleUploadedFile("tracks.trk", b"fake-trk-bytes")

        video_path, trk_path, metadata = ProjectFileStorageService.save("demo", video_file, trk_file)
        assert video_path.endswith(".mp4")
        assert trk_path.endswith(".trk")
        assert metadata == {
            "fps": 30.0,
            "width": 1280,
            "height": 720,
            "duration": 10.0,
            "total_frames": 300,
        }

    def test_save_converts_non_mp4_via_ffmpeg_and_removes_original(
        self, tmp_media_root, mock_media_subprocess
    ):
        avi_file = SimpleUploadedFile("raw.avi", b"raw-avi-bytes")
        trk_file = SimpleUploadedFile("tracks.trk", b"trk-bytes")

        video_path, trk_path, metadata = ProjectFileStorageService.save(
            "converted_proj", avi_file, trk_file
        )
        assert video_path.endswith("_converted.mp4")
        assert trk_path.endswith(".trk")
        assert metadata["total_frames"] == 150

    def test_build_stream_urls(self):
        assert ProjectFileStorageService.build_stream_urls(1, None) == (None, None)
        req = RequestFactory().get("/")
        video_url, trk_url = ProjectFileStorageService.build_stream_urls(7, req)
        assert video_url.endswith("/api/v1/videos/7/project-stream/")
        assert trk_url.endswith("/api/v1/videos/7/project-stream-trk/")


class TestProjectUploadAndBulkInsertService:
    def test_make_json_serializable_handles_numpy_and_nested_containers(self):
        payload = {
            "scalar": np.array([7]),
            "array": np.array([[1, 2], [3, 4]]),
            "np_int": np.int64(9),
            "np_float": np.float32(1.5),
            "pair": (np.int64(1), [np.float64(2.5)]),
        }
        result = ProjectUploadService.make_json_serializable(payload)
        assert result == {
            "scalar": 7,
            "array": [[1, 2], [3, 4]],
            "np_int": 9,
            "np_float": 1.5,
            "pair": [1, [2.5]],
        }

    @pytest.mark.django_db(transaction=True)
    def test_project_upload_service_dispatches_background_tasks_on_commit(
        self, tmp_media_root, tmp_path, mock_media_subprocess, mock_background_executor
    ):
        trk_src = make_tracklet_trk(tmp_path / "upload.trk", n_frames=4, n_targets=2, n_landmarks=1)
        video_upload = SimpleUploadedFile("sample.mp4", b"fake-mp4-data", content_type="video/mp4")
        trk_upload = SimpleUploadedFile("upload.trk", trk_src.read_bytes(), content_type="application/octet-stream")

        request = APIRequestFactory().post("/api/v1/videos/project-upload/")
        result = ProjectUploadService.create(
            project_name="Uploaded Project",
            video_file=video_upload,
            tracking_file=trk_upload,
            request=request,
        )

        assert result["rows_inserted"] == 8
        assert Project.objects.filter(project_id=result["project_id"]).exists()
        submitted_fns = [fn for fn, _, _ in mock_background_executor]
        assert ConfusionStoreService.generate in submitted_fns
        assert ObjectLinkingService.generate in submitted_fns

    @pytest.mark.django_db
    def test_frame_object_bulk_insert_with_tracklet_trk(self, tmp_path):
        project = ProjectFactory()
        for frame_no in range(5):
            VideoFrameFactory(project_id=project, frame_no=frame_no)

        trk_path = make_tracklet_trk(tmp_path / "sample.trk", n_frames=5, n_targets=2)
        trk = Trk(str(trk_path))
        total = FrameObjectBulkInsertService.insert(project_id=project.project_id, trk=trk)
        assert total == 10
        assert FrameObject.objects.filter(frame__project_id=project).count() == 10

    @pytest.mark.django_db
    def test_frame_object_bulk_insert_sanitizes_inf_and_uses_fallback_ids(self):
        project = ProjectFactory()
        VideoFrameFactory(project_id=project, frame_no=0)
        fake_trk = MagicMock()
        fake_trk.pTrkiTgt = None
        fake_trk.T0 = 0
        fake_trk.T1 = 0
        fake_trk.pTrkConf = None
        fake_trk.pTrkTag = None
        fake_trk.pTrkTS = None
        arr = np.array([[[10.0], [20.0]], [[np.inf], [30.0]]], dtype=float)
        fake_trk.getframe.return_value = arr

        total = FrameObjectBulkInsertService.insert(project_id=project.project_id, trk=fake_trk)
        assert total == 1
        obj = FrameObject.objects.get(frame__project_id=project, object_id=0)
        assert obj.coordinates == [[10.0, 20.0], [None, 30.0]]

    @pytest.mark.django_db
    def test_project_deletion_service_removes_media_and_db_record(self, tmp_media_root):
        video_dir = tmp_media_root / "video_folder"
        trk_dir = tmp_media_root / "track_folder"
        video_dir.mkdir(parents=True, exist_ok=True)
        trk_dir.mkdir(parents=True, exist_ok=True)

        (video_dir / "clip.mp4").write_bytes(b"video-bytes")
        (trk_dir / "clip.trk").write_bytes(b"trk-bytes")

        project = ProjectFactory(video_name="clip.mp4", trk_file_name="clip.trk")
        export_dir = tmp_media_root / "trk_exports" / str(project.project_id)
        export_dir.mkdir(parents=True, exist_ok=True)
        (export_dir / "v1.trk").write_bytes(b"exp-bytes")

        deleted, _ = ProjectDeletionService.delete_project(project.project_id)
        assert deleted is True
        assert not Project.objects.filter(project_id=project.project_id).exists()
        assert not (video_dir / "clip.mp4").exists()
        assert not (trk_dir / "clip.trk").exists()
        assert not export_dir.exists()
