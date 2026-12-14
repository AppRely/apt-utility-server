import gzip
import json
import zlib
from pathlib import Path

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from rest_framework import status

from src.video.models import FrameConfusion, Project
from src.video.services.confusion_store_service import ConfusionStoreService
from src.video.services.frame_object_range_no_fallback_service import (
    FrameObjectRangeNoFallbackService,
)
from src.video.tests.factories import (
    ActivityLogFactory,
    FrameConfusionFactory,
    FrameObjectFactory,
    ObjectTrackFactory,
    ProjectFactory,
    VideoFrameFactory,
    create_project_frames,
    make_tracklet_trk,
)


@pytest.mark.django_db
class TestVideoReadViews:
    def _seed_project(self):
        project = ProjectFactory(project_name="Alpha Project", confusion_status="COMPLETED")
        frames = create_project_frames(project, 6)
        ObjectTrackFactory(project_id=project, object_id=1, start_frame=0, end_frame=4)
        ObjectTrackFactory(project_id=project, object_id=2, start_frame=0, end_frame=4)
        for f in range(0, 5):
            FrameObjectFactory(frame=frames[f], object_id=1, coordinates=[[float(f) * 10, 0.0]])
            FrameObjectFactory(frame=frames[f], object_id=2, coordinates=[[float(f) * 10, 5.0]])
        return project, frames

    def test_project_list_paginates(self, api_client):
        self._seed_project()
        ProjectFactory(project_name="Beta Project")
        ProjectFactory(project_name="Gamma Project")
        res = api_client.get("/api/v1/videos/project-list/?page=1&page_size=2")
        assert res.status_code == status.HTTP_200_OK
        assert res.data["pagination"]["total_items"] >= 3
        assert len(res.data["data"]) == 2

    def test_frame_and_frame_object_range_endpoints_and_boundaries(self, api_client):
        project, _ = self._seed_project()
        pid = project.project_id

        frame_res = api_client.get(f"/api/v1/videos/frame/?video={pid}&frame=1")
        assert frame_res.status_code == status.HTTP_200_OK
        assert len(frame_res.data["data"]["objects"]) == 2
        assert api_client.get("/api/v1/videos/frame/?video=999999&frame=0").status_code == 400

        range_res = api_client.get(f"/api/v1/videos/{pid}/frame-object-range/?start=0&end=2")
        assert range_res.status_code == status.HTTP_200_OK
        assert len(range_res.data["data"]["objects"]) == 2
        assert api_client.get(f"/api/v1/videos/{pid}/frame-object-range/?start=0&end=99").status_code == 404
        assert api_client.get(f"/api/v1/videos/{pid}/frame-object-range/?start=5&end=1").status_code == 400
        assert api_client.get(f"/api/v1/videos/{pid}/frame-object-range/?start=-1&end=2").status_code == 400
        assert api_client.get(f"/api/v1/videos/{pid}/frame-object-range/?start=0&end=950").status_code == 400

    def test_frame_object_range_no_fallback_returns_gzip_hex_payload(self, api_client):
        project, _ = self._seed_project()
        pid = project.project_id
        res = api_client.get(f"/api/v1/videos/{pid}/frame-object-range-no-fallback/?start=0&end=2")
        assert res.status_code == status.HTTP_200_OK
        raw_bytes = bytes.fromhex(res.data["data"])
        decoded = json.loads(gzip.decompress(raw_bytes).decode("utf-8"))
        assert len(decoded["objects"]) == 2

    def test_frame_object_range_no_fallback_service_handles_duplicates_and_empty(self):
        project = ProjectFactory()
        f0 = VideoFrameFactory(project_id=project, frame_no=0)
        f1 = VideoFrameFactory(project_id=project, frame_no=1)
        f2 = VideoFrameFactory(project_id=project, frame_no=2)
        FrameObjectFactory(frame=f0, object_id=1, coordinates=[[10.0, 20.0]])
        FrameObjectFactory(frame=f1, object_id=1, coordinates=[[10.0, 20.0]])
        FrameObjectFactory(frame=f2, object_id=1, coordinates=[[None, None]])

        payload = FrameObjectRangeNoFallbackService.fetch(
            project_id=project.project_id,
            start_frame=0,
            end_frame=2,
        )
        assert len(payload) == 1
        assert len(payload[0]["frames"]) == 2
        assert payload[0]["frames"][1]["average"] is None

    def test_frame_timeline_zlib_debug_and_invalid_project(self, api_client):
        project, _ = self._seed_project()
        pid = project.project_id
        debug_res = api_client.get(f"/api/v1/videos/{pid}/frame-timeline/?start=0&end=2&object_ids=2,1&debug=true")
        assert debug_res.status_code == status.HTTP_200_OK
        assert "0" in debug_res.data["data"]["f"] or 0 in debug_res.data["data"]["f"]

        bin_res = api_client.get(f"/api/v1/videos/{pid}/frame-timeline/?start=0&end=2&object_ids=2,1")
        assert bin_res.status_code == status.HTTP_200_OK
        payload = json.loads(zlib.decompress(bin_res.content).decode("utf-8"))
        assert "f" in payload

        assert api_client.get("/api/v1/videos/999999/frame-timeline/").status_code == 400

    def test_unique_ids_list_and_detail(self, api_client):
        project, _ = self._seed_project()
        pid = project.project_id
        res = api_client.get(f"/api/v1/videos/{pid}/unique-ids/")
        assert res.status_code == status.HTTP_200_OK
        ids = {obj["object_id"] for obj in res.data["data"]["objects"]}
        assert ids == {1, 2}

        detail = api_client.get(f"/api/v1/videos/{pid}/unique-ids/1/?frame=2")
        assert detail.status_code == status.HTTP_200_OK
        assert detail.data["data"]["start_frame"] == 0
        assert detail.data["data"]["end_frame"] == 4
        assert detail.data["data"]["is_inside"] is True


@pytest.mark.django_db
class TestVideoStreamingAndProjectLifecycleViews:
    def test_project_stream_full_range_and_404s(self, api_client, tmp_media_root):
        project_no_name = ProjectFactory(video_name="")
        assert api_client.get(f"/api/v1/videos/{project_no_name.project_id}/project-stream/").status_code == 404

        project = ProjectFactory(video_name="demo.mp4")
        assert api_client.get(f"/api/v1/videos/{project.project_id}/project-stream/").status_code == 404

        video_dir = Path(tmp_media_root) / "video_folder"
        video_dir.mkdir(parents=True, exist_ok=True)
        (video_dir / "demo.mp4").write_bytes(b"0123456789abcdef")

        res_full = api_client.get(f"/api/v1/videos/{project.project_id}/project-stream/")
        assert res_full.status_code == 200
        assert b"".join(res_full.streaming_content) == b"0123456789abcdef"

        res_range = api_client.get(
            f"/api/v1/videos/{project.project_id}/project-stream/",
            HTTP_RANGE="bytes=0-3",
        )
        assert res_range.status_code == 206
        assert b"".join(res_range.streaming_content) == b"0123"

    def test_project_stream_trk_download_and_404s(self, api_client, tmp_media_root):
        project_no_trk = ProjectFactory(trk_file_name="")
        assert api_client.get(f"/api/v1/videos/{project_no_trk.project_id}/project-stream-trk/").status_code == 404

        project = ProjectFactory(trk_file_name="demo.trk")
        assert api_client.get(f"/api/v1/videos/{project.project_id}/project-stream-trk/").status_code == 404

        track_dir = Path(tmp_media_root) / "track_folder"
        track_dir.mkdir(parents=True, exist_ok=True)
        (track_dir / "demo.trk").write_bytes(b"trk-binary-data")

        res = api_client.get(f"/api/v1/videos/{project.project_id}/project-stream-trk/")
        assert res.status_code == 200
        assert b"".join(res.streaming_content) == b"trk-binary-data"

    def test_export_trk_and_delete_project_endpoints(self, api_client, tmp_media_root):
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

        assert api_client.post("/api/v1/videos/export-trk/", {"project_id": 999999}, format="json").status_code == 400

        res_export = api_client.post("/api/v1/videos/export-trk/", {"project_id": project.project_id}, format="json")
        assert res_export.status_code == 200
        assert res_export.json()["data"]["project_id"] == project.project_id

        assert api_client.delete("/api/v1/videos/999999/delete-project/").status_code == 400
        res_delete = api_client.delete(f"/api/v1/videos/{project.project_id}/delete-project/")
        assert res_delete.status_code == 200
        assert not Project.objects.filter(project_id=project.project_id).exists()

    def test_project_upload_creates_project_and_rejects_duplicate_or_missing(
        self,
        api_client,
        tmp_media_root,
        tmp_path,
        mock_media_subprocess,
        mock_background_executor,
        django_capture_on_commit_callbacks,
    ):
        assert api_client.post("/api/v1/videos/project-upload/", {}, format="multipart").status_code == 400

        trk_path = make_tracklet_trk(tmp_path / "upload.trk", n_frames=3, n_targets=1, n_landmarks=2)
        video_upload = SimpleUploadedFile("clip.mp4", b"mp4-bytes", content_type="video/mp4")
        trk_upload = SimpleUploadedFile("upload.trk", trk_path.read_bytes(), content_type="application/octet-stream")

        with django_capture_on_commit_callbacks(execute=True):
            res = api_client.post(
                "/api/v1/videos/project-upload/",
                {
                    "project_name": "UploadedDemo",
                    "video_file": video_upload,
                    "tracking_file": trk_upload,
                },
                format="multipart",
            )
        assert res.status_code == 201
        data = res.json()["data"]
        assert Project.objects.filter(project_id=data["project_id"], project_name="UploadedDemo").exists()
        assert data["rows_inserted"] == 3
        assert len(mock_background_executor) == 2

        dup_res = api_client.post(
            "/api/v1/videos/project-upload/",
            {
                "project_name": "UploadedDemo",
                "video_file": SimpleUploadedFile("clip2.mp4", b"mp4-bytes", content_type="video/mp4"),
                "tracking_file": SimpleUploadedFile("upload2.trk", trk_path.read_bytes()),
            },
            format="multipart",
        )
        assert dup_res.status_code == 400


@pytest.mark.django_db
class TestVideoMutationAndConfusionViews:
    def test_undo_and_redo_validation_errors_when_empty(self, api_client):
        project = ProjectFactory()
        assert api_client.post("/api/v1/videos/undo/", {"project_id": project.project_id}, format="json").status_code == 400
        assert api_client.post("/api/v1/videos/redo/", {"project_id": project.project_id}, format="json").status_code == 400
        assert api_client.post("/api/v1/videos/undo/", {}, format="json").status_code == 400

    def test_confusion_table_generate_status_recalculate_and_validation(self, api_client, mock_background_executor):
        project = ProjectFactory(confusion_status="COMPLETED")
        frames = create_project_frames(project, 4)
        for obj_id in [1, 2, 3]:
            ObjectTrackFactory(project_id=project, object_id=obj_id, start_frame=0, end_frame=1)
            FrameObjectFactory(frame=frames[0], object_id=obj_id, coordinates=[[1.0 * obj_id, 2.0]])

        ConfusionStoreService.generate(project_id=project.project_id)
        project.refresh_from_db()
        assert FrameConfusion.objects.filter(project=project).exists()

        res_table = api_client.get(f"/api/v1/videos/{project.project_id}/confusion-table/?start=0&end=5")
        assert res_table.status_code == 200
        assert res_table.data["data"]["total_rows"] >= 1

        assert api_client.get(f"/api/v1/videos/{project.project_id}/confusion-table/?start=10&end=5").status_code == 400
        assert api_client.get(f"/api/v1/videos/{project.project_id}/confusion-table/?start=0&end=6000").status_code == 400
        assert api_client.get("/api/v1/videos/999999/confusion-table/").status_code == 400

        res_status = api_client.get(f"/api/v1/videos/{project.project_id}/confusion-table/?status=true")
        assert res_status.status_code == 200
        assert res_status.json()["confusion_status"] == "COMPLETED"

        res_recalc = api_client.get(f"/api/v1/videos/{project.project_id}/confusion-table/?recalculate=true")
        assert res_recalc.status_code == 200
        assert len(mock_background_executor) == 1

        res_busy = api_client.get(f"/api/v1/videos/{project.project_id}/confusion-table/?recalculate=true")
        assert res_busy.status_code == 200
        assert res_busy.json()["status"] == "processing"

        res_table_busy = api_client.get(f"/api/v1/videos/{project.project_id}/confusion-table/")
        assert res_table_busy.status_code == 200
        assert res_table_busy.json()["status"] == "processing"

    def test_activity_logs_lists_multiple_operations_and_rejects_invalid_project(self, api_client):
        project = ProjectFactory()
        ActivityLogFactory(project_id=project, operation="link", objects_data={"obj1": {"object_id": 1}, "obj2": {"object_id": 2}})
        ActivityLogFactory(project_id=project, operation="bulk_link", objects_data={"master_object_id": 1, "objects": [{"object_id": 1}, {"object_id": 2}]})
        ActivityLogFactory(project_id=project, operation="bulk_delete", objects_data={"objects": [{"object_id": 3, "start_frame": 0, "end_frame": 5}]})
        ActivityLogFactory(project_id=project, operation="swap", objects_data={"obj1": {"object_id": 4}, "obj2": {"object_id": 5}, "frame_no": 2})
        ActivityLogFactory(project_id=project, operation="clip", objects_data={"object_id": 6, "start_frame": 1, "end_frame": 4})
        ActivityLogFactory(project_id=project, operation="break", objects_data={"object_id": 7, "new_object_id": 8, "frame_no": 3})
        ActivityLogFactory(
            project_id=project,
            operation="interpolate_all",
            objects_data={"total_trajectories_modified": 1, "total_gaps_filled": 1, "total_frames_created": 2, "objects": [{"object_id": 1}]},
        )

        res = api_client.get(f"/api/v1/videos/activity/logs/?video_id={project.project_id}")
        assert res.status_code == 200
        assert len(res.json()["data"]["logs"]) == 7
        assert api_client.get("/api/v1/videos/activity/logs/?video_id=999999").status_code == 400

    def test_interpolate_matching_and_clip_suggestion_endpoints(self, api_client):
        project = ProjectFactory(confusion_status="COMPLETED")
        frames = [VideoFrameFactory(project_id=project, frame_no=i) for i in range(6)]
        ObjectTrackFactory(project_id=project, object_id=1, start_frame=0, end_frame=5)
        ObjectTrackFactory(project_id=project, object_id=2, start_frame=3, end_frame=5)
        FrameObjectFactory(frame=frames[0], object_id=1, coordinates=[[0.0, 0.0]])
        FrameObjectFactory(frame=frames[1], object_id=1, coordinates=[[10.0, 0.0]])
        FrameObjectFactory(frame=frames[3], object_id=1, coordinates=[[30.0, 0.0]])
        FrameObjectFactory(frame=frames[5], object_id=1, coordinates=[[50.0, 0.0]])
        FrameObjectFactory(frame=frames[3], object_id=2, coordinates=[[31.0, 0.0]])
        FrameObjectFactory(frame=frames[4], object_id=2, coordinates=[[41.0, 0.0]])
        FrameConfusionFactory(project=project, frame_no=1, current_object_id=1, confusion_score=0.7)

        assert api_client.post(
            f"/api/v1/videos/{project.project_id}/interpolate-trajectory/",
            {"object_id": 1, "start_frame": 1, "end_frame": 3},
            format="json",
        ).status_code == 200
        assert api_client.post(
            f"/api/v1/videos/{project.project_id}/interpolate-trajectory/",
            {"object_id": 1, "start_frame": 5, "end_frame": 2},
            format="json",
        ).status_code == 400
        assert api_client.post(
            f"/api/v1/videos/{project.project_id}/interpolate-trajectory/",
            {"source_object_id": 1, "source_end_frame": 5, "target_object_id": 1, "target_start_frame": 3},
            format="json",
        ).status_code == 400

        assert api_client.post(
            f"/api/v1/videos/{project.project_id}/trajectory-linking-suggestions/",
            {"object_id": 1, "break_start": 4, "break_end": 4},
            format="json",
        ).status_code == 200
        assert api_client.post(
            f"/api/v1/videos/{project.project_id}/trajectory-linking-suggestions/",
            {"object_id": 1, "break_start": 5, "break_end": 2},
            format="json",
        ).status_code == 400

        assert api_client.post(
            f"/api/v1/videos/{project.project_id}/trajectory-clip-suggestions/",
            {"object_id": 1, "start_frame": 0, "end_frame": 5},
            format="json",
        ).status_code == 200
        assert api_client.post(
            f"/api/v1/videos/{project.project_id}/trajectory-clip-suggestions/",
            {"object_id": 1, "start_frame": 5, "end_frame": 1},
            format="json",
        ).status_code == 400
