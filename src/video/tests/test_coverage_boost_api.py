from pathlib import Path

import pytest
from rest_framework.test import APIClient

from src.notifications import services as notification_services
from src.video.models import Project
from src.video.tests.factories import (
    FrameObjectFactory,
    ObjectTrackFactory,
    ProjectFactory,
    VideoFrameFactory,
    make_tracklet_trk,
)


@pytest.mark.django_db
class TestStreamingAndFileEndpoints:
    def test_project_stream_full_range_and_404s(self, tmp_media_root):
        client = APIClient()
        project_no_name = ProjectFactory(video_name="")
        res_missing_name = client.get(f"/api/v1/videos/{project_no_name.project_id}/project-stream/")
        assert res_missing_name.status_code == 404

        project = ProjectFactory(video_name="demo.mp4")
        res_missing_file = client.get(f"/api/v1/videos/{project.project_id}/project-stream/")
        assert res_missing_file.status_code == 404

        video_dir = Path(tmp_media_root) / "video_folder"
        video_dir.mkdir(parents=True, exist_ok=True)
        (video_dir / "demo.mp4").write_bytes(b"0123456789abcdef")

        res_full = client.get(f"/api/v1/videos/{project.project_id}/project-stream/")
        assert res_full.status_code == 200
        assert b"".join(res_full.streaming_content) == b"0123456789abcdef"

        res_range = client.get(
            f"/api/v1/videos/{project.project_id}/project-stream/",
            HTTP_RANGE="bytes=0-3",
        )
        assert res_range.status_code == 206
        assert b"".join(res_range.streaming_content) == b"0123"

    def test_project_stream_trk_download_and_404s(self, tmp_media_root):
        client = APIClient()
        project_no_trk = ProjectFactory(trk_file_name="")
        assert (
            client.get(f"/api/v1/videos/{project_no_trk.project_id}/project-stream-trk/").status_code
            == 404
        )

        project = ProjectFactory(trk_file_name="demo.trk")
        assert (
            client.get(f"/api/v1/videos/{project.project_id}/project-stream-trk/").status_code
            == 404
        )

        track_dir = Path(tmp_media_root) / "track_folder"
        track_dir.mkdir(parents=True, exist_ok=True)
        (track_dir / "demo.trk").write_bytes(b"trk-binary-data")

        res = client.get(f"/api/v1/videos/{project.project_id}/project-stream-trk/")
        assert res.status_code == 200
        assert b"".join(res.streaming_content) == b"trk-binary-data"

    def test_export_trk_and_delete_project_endpoints(self, tmp_media_root):
        client = APIClient()
        trk_dir = Path(tmp_media_root) / "track_folder"
        trk_dir.mkdir(parents=True, exist_ok=True)
        make_tracklet_trk(trk_dir / "source.trk", n_frames=2, n_targets=1, n_landmarks=2)

        project = ProjectFactory(trk_file_name="source.trk", total_frames=2, skeleton_graph=[[0, 1]])
        f0 = VideoFrameFactory(project_id=project, frame_no=0)
        VideoFrameFactory(project_id=project, frame_no=1)
        ObjectTrackFactory(project_id=project, object_id=1, start_frame=0, end_frame=0)
        FrameObjectFactory(
            frame=f0,
            object_id=1,
            coordinates=[[10.0, 20.0], [15.0, 25.0]],
            confidence=[0.9, 0.8],
        )

        bad_export = client.post("/api/v1/videos/export-trk/", {"project_id": 999999}, format="json")
        assert bad_export.status_code == 400

        res_export = client.post(
            "/api/v1/videos/export-trk/",
            {"project_id": project.project_id},
            format="json",
        )
        assert res_export.status_code == 200
        assert res_export.json()["data"]["project_id"] == project.project_id

        bad_delete = client.delete("/api/v1/videos/999999/delete-project/")
        assert bad_delete.status_code == 400

        res_delete = client.delete(f"/api/v1/videos/{project.project_id}/delete-project/")
        assert res_delete.status_code == 200
        assert not Project.objects.filter(project_id=project.project_id).exists()


@pytest.mark.django_db
class TestUndoRedoConfusionAndTimelineValidation:
    def test_undo_and_redo_validation_errors_when_empty(self):
        client = APIClient()
        project = ProjectFactory()

        res_undo = client.post("/api/v1/videos/undo/", {"project_id": project.project_id}, format="json")
        assert res_undo.status_code == 400

        res_redo = client.post("/api/v1/videos/redo/", {"project_id": project.project_id}, format="json")
        assert res_redo.status_code == 400

        res_bad = client.post("/api/v1/videos/undo/", {}, format="json")
        assert res_bad.status_code == 400

    def test_confusion_status_recalculate_and_validation(self, mock_background_executor):
        client = APIClient()
        project = ProjectFactory(confusion_status="COMPLETED")

        res_bad_range = client.get(f"/api/v1/videos/{project.project_id}/confusion-table/?start=10&end=5")
        assert res_bad_range.status_code == 400

        res_huge_range = client.get(f"/api/v1/videos/{project.project_id}/confusion-table/?start=0&end=6000")
        assert res_huge_range.status_code == 400

        res_missing_proj = client.get("/api/v1/videos/999999/confusion-table/")
        assert res_missing_proj.status_code == 400

        res_status = client.get(f"/api/v1/videos/{project.project_id}/confusion-table/?status=true")
        assert res_status.status_code == 200
        assert res_status.json()["confusion_status"] == "COMPLETED"

        res_recalc = client.get(f"/api/v1/videos/{project.project_id}/confusion-table/?recalculate=true")
        assert res_recalc.status_code == 200
        assert len(mock_background_executor) == 1

        res_busy = client.get(f"/api/v1/videos/{project.project_id}/confusion-table/?recalculate=true")
        assert res_busy.status_code == 200
        assert res_busy.json()["status"] == "processing"

        res_table_busy = client.get(f"/api/v1/videos/{project.project_id}/confusion-table/")
        assert res_table_busy.status_code == 200
        assert res_table_busy.json()["status"] == "processing"

    def test_frame_timeline_invalid_project_returns_400(self):
        client = APIClient()
        res = client.get("/api/v1/videos/999999/frame-timeline/")
        assert res.status_code == 400


class TestNotificationService:
    def test_notify_dispatches_email_channel(self, monkeypatch):
        sent = []
        monkeypatch.setattr(
            notification_services.EmailChannel,
            "send",
            staticmethod(lambda **kwargs: sent.append(kwargs)),
        )
        notification_services.notify(
            notification_services.ACTIVITY_USER_RESETS_PASS,
            email_to=["user@example.com"],
            context={"reset_url": "https://example.com/reset"},
        )
        assert len(sent) == 1
        assert sent[0]["to"] == ["user@example.com"]
