from types import SimpleNamespace
from unittest.mock import MagicMock

import numpy as np
import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import RequestFactory

from src.video.TrkFile import Trk
from src.video.models import FrameConfusion, FrameObject, ObjectTrack
from src.video.services.confusion_service import ConfusionTableService
from src.video.services.confusion_store_service import ConfusionStoreService
from src.video.services.frame_object_bulk_insert_service import FrameObjectBulkInsertService
from src.video.services.object_lifecycle_service import ObjectLifecycleService
from src.video.services.project_file_storage_service import ProjectFileStorageService
from src.video.services.trajectory_matching_service import (
    CoordinateCentroid,
    MatchingContext,
    PredictedDistanceMetric,
    TrajectorySampleRepository,
)
from src.video.tests.factories import (
    FrameConfusionFactory,
    FrameObjectFactory,
    ObjectTrackFactory,
    ProjectFactory,
    VideoFrameFactory,
    make_tracklet_trk,
)


@pytest.mark.django_db
class TestObjectLifecycleService:
    def test_get_active_deactivate_and_swap_objects(self):
        project = ProjectFactory()
        track1 = ObjectTrackFactory(project_id=project, object_id=1, start_frame=0, end_frame=5)
        track2 = ObjectTrackFactory(project_id=project, object_id=2, start_frame=0, end_frame=5)

        fetched = ObjectLifecycleService.get_active_object(project.project_id, 1)
        assert fetched.pk == track1.pk

        ObjectLifecycleService.swap_objects(track1, track2, sentinel=-999)
        track1.refresh_from_db()
        track2.refresh_from_db()
        assert track1.object_id == 2
        assert track1.operation_note == "swap_with_object_2"
        assert track2.object_id == 1
        assert track2.operation_note == "swap_with_object_1"

        ObjectLifecycleService.deactivate_object(track1, "merged_away")
        track1.refresh_from_db()
        assert track1.object_status == 0
        assert track1.operation_note == "merged_away"

        with pytest.raises(ObjectTrack.DoesNotExist):
            ObjectLifecycleService.get_active_object(project.project_id, 2)

    def test_fetch_handles_active_missing_lifecycle_and_missing_frame_data(self):
        project = ProjectFactory()
        frame0 = VideoFrameFactory(project_id=project, frame_no=0)
        VideoFrameFactory(project_id=project, frame_no=1)
        ObjectTrackFactory(project_id=project, object_id=10, start_frame=0, end_frame=2)
        FrameObjectFactory(frame=frame0, object_id=10)

        active = ObjectLifecycleService.fetch(project.project_id, 10, 0)
        assert active["is_active"] is True
        assert active["is_inside"] is True
        assert active["start_frame"] == 0
        assert active["end_frame"] == 2

        no_data = ObjectLifecycleService.fetch(project.project_id, 10, 1)
        assert no_data["is_active"] is False
        assert no_data["message"] == "No data at this frame"

        no_lifecycle = ObjectLifecycleService.fetch(project.project_id, 10, 99)
        assert no_lifecycle["is_active"] is False
        assert no_lifecycle["message"] == "No active lifecycle at this frame"


@pytest.mark.django_db
class TestConfusionServices:
    def test_confusion_store_generate_and_fetch_frame_objects(self):
        project = ProjectFactory()
        frame0 = VideoFrameFactory(project_id=project, frame_no=0)
        FrameObjectFactory(frame=frame0, object_id=1, coordinates={"x": 100.0, "y": 100.0})
        FrameObjectFactory(frame=frame0, object_id=2, coordinates=[[110.0, 105.0], [112.0, 107.0]])
        FrameObjectFactory(frame=frame0, object_id=3, coordinates=[120.0, 110.0])
        FrameObjectFactory(frame=frame0, object_id=4, coordinates=[])

        objs = ConfusionStoreService._fetch_frame_objects(project_id=project.project_id, frame_no=0)
        assert {o["object_id"] for o in objs} == {1, 2, 3}

        result = ConfusionStoreService.generate(project_id=project.project_id)
        project.refresh_from_db()
        assert result["status"] == "success"
        assert result["crowd_events_stored"] == 1
        assert project.confusion_status == "COMPLETED"
        event = FrameConfusion.objects.get(project=project)
        assert event.event_type == "CROWD"
        assert event.nearby_object_count == 2

    def test_confusion_table_service_filters_and_orders(self):
        project = ProjectFactory()
        e1 = FrameConfusionFactory(
            project=project,
            frame_no=5,
            current_object_id=1,
            confusion_score=0.4,
            is_crowded=False,
            event_type="AMBIGUITY",
        )
        e2 = FrameConfusionFactory(
            project=project,
            frame_no=15,
            current_object_id=2,
            confusion_score=0.9,
            is_crowded=True,
            event_type="CROWD",
        )

        rows = list(
            ConfusionTableService.fetch(
                project_id=project.project_id,
                start_frame=10,
                end_frame=20,
                query_params={
                    "is_crowded": "true",
                    "event_type": "CROWD",
                    "min_score": 0.5,
                    "ordering": "invalid_column",
                },
            )
        )
        assert [r.id for r in rows] == [e2.id]
        assert e1.id not in [r.id for r in rows]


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

    def test_build_stream_urls(self):
        assert ProjectFileStorageService.build_stream_urls(1, None) == (None, None)
        req = RequestFactory().get("/")
        video_url, trk_url = ProjectFileStorageService.build_stream_urls(7, req)
        assert video_url.endswith("/api/v1/videos/7/project-stream/")
        assert trk_url.endswith("/api/v1/videos/7/project-stream-trk/")


@pytest.mark.django_db
class TestBulkInsertAndMatchingServices:
    def test_frame_object_bulk_insert_with_tracklet_trk(self, tmp_path):
        project = ProjectFactory()
        for frame_no in range(5):
            VideoFrameFactory(project_id=project, frame_no=frame_no)

        trk_path = make_tracklet_trk(tmp_path / "sample.trk", n_frames=5, n_targets=2)
        trk = Trk(str(trk_path))
        total = FrameObjectBulkInsertService.insert(project_id=project.project_id, trk=trk)
        assert total == 10
        assert FrameObject.objects.filter(frame__project_id=project).count() == 10

    def test_frame_object_bulk_insert_sanitizes_nan_and_inf_and_fallback_ids(self):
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

    def test_coordinate_centroid_and_matching_repository(self):
        assert CoordinateCentroid.extract([0, 0, 10, 20]) == (5.0, 10.0)
        assert CoordinateCentroid.extract([[0, 0], [10, 20]]) == (5.0, 10.0)
        assert CoordinateCentroid.extract([]) is None

        project = ProjectFactory()
        frames = [VideoFrameFactory(project_id=project, frame_no=i) for i in range(6)]
        ObjectTrackFactory(project_id=project, object_id=1, start_frame=0, end_frame=5)
        ObjectTrackFactory(project_id=project, object_id=2, start_frame=3, end_frame=5)
        FrameObjectFactory(frame=frames[0], object_id=1, coordinates=[[0.0, 0.0]])
        FrameObjectFactory(frame=frames[1], object_id=1, coordinates=[[10.0, 0.0]])
        FrameObjectFactory(frame=frames[5], object_id=1, coordinates=[[50.0, 0.0]])
        FrameObjectFactory(frame=frames[3], object_id=2, coordinates=[[30.0, 0.0]])
        FrameObjectFactory(frame=frames[4], object_id=2, coordinates=[[40.0, 0.0]])

        before, after = TrajectorySampleRepository.source_samples(
            project_id=project.project_id,
            object_id=1,
            break_start=2,
            break_end=2,
        )
        assert before == [(0, (0.0, 0.0)), (1, (10.0, 0.0))]
        assert after == [(5, (50.0, 0.0))]

        cands = TrajectorySampleRepository.candidates(
            project_id=project.project_id,
            source_object_id=1,
            target_frame=3,
            end_frame=5,
        )
        assert 2 in cands
        assert cands[2][0] == (3, (30.0, 0.0))

        metric = PredictedDistanceMetric()
        assert metric.score(MatchingContext([], [], [], target_frame=3)) == 0.0
        score = metric.score(
            MatchingContext(
                source_before=before,
                source_after=after,
                candidate=cands[2],
                target_frame=3,
            )
        )
        assert score == pytest.approx(1.0)
