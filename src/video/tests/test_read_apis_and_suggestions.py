import gzip
import json
import zlib

from django.utils import timezone
import pytest
from rest_framework import status
from rest_framework.test import APITestCase

from src.video.models import FrameConfusion, ObjectLinkingSuggestion
from src.video.services.confusion_store_service import ConfusionStoreService
from src.video.services.object_linking_suggestion_service import ObjectLinkingService
from src.video.services.trajectory_clip_suggestion_service import TrajectoryClipSuggestionService
from src.video.services.trajectory_matching_service import TrajectoryMatchingService
from src.video.tests.factories import (
    FrameObjectFactory,
    ObjectTrackFactory,
    ProjectFactory,
    create_project_frames,
)


class _FakeClipRepository:
    def __init__(self, samples, fps=30.0):
        self._samples = samples
        self._fps = fps

    def project_fps(self, project_id):
        return self._fps

    def fetch(self, *, project_id, object_id, start_frame, end_frame):
        return self._samples


class _FakeMatchingRepository:
    def source_samples(self, *, project_id, object_id, break_start, break_end):
        before = [(0, (0.0, 0.0)), (1, (5.0, 0.0)), (2, (10.0, 0.0))]
        after = [(5, (25.0, 0.0)), (6, (30.0, 0.0))]
        return before, after

    def candidates(self, *, project_id, source_object_id, target_frame, end_frame):
        return {
            2: [(3, (15.0, 0.0)), (4, (20.0, 0.0))],
            3: [(3, (500.0, 500.0)), (4, (520.0, 520.0))],
        }


class TestReadAPIsAndSuggestions(APITestCase):
    """Tests read endpoints (compressed & JSON), confusion generation, and suggestion services."""

    def setUp(self):
        self.project = ProjectFactory(project_name="Alpha Project")
        self.frames = create_project_frames(self.project, 6)
        ObjectTrackFactory(project_id=self.project, object_id=1, start_frame=0, end_frame=4)
        ObjectTrackFactory(project_id=self.project, object_id=2, start_frame=0, end_frame=4)
        for f in range(0, 5):
            FrameObjectFactory(frame=self.frames[f], object_id=1, coordinates=[[float(f) * 10, 0.0]])
            FrameObjectFactory(frame=self.frames[f], object_id=2, coordinates=[[float(f) * 10, 5.0]])

    def test_project_list_paginates(self):
        ProjectFactory(project_name="Beta Project")
        ProjectFactory(project_name="Gamma Project")
        res = self.client.get("/api/v1/videos/project-list/?page=1&page_size=2")
        assert res.status_code == status.HTTP_200_OK
        assert res.data["pagination"]["total_items"] >= 3
        assert len(res.data["data"]) == 2

    def test_frame_endpoint_and_range_endpoints(self):
        pid = self.project.project_id
        frame_res = self.client.get(f"/api/v1/videos/frame/?video={pid}&frame=1")
        assert frame_res.status_code == status.HTTP_200_OK
        assert len(frame_res.data["data"]["objects"]) == 2

        range_res = self.client.get(f"/api/v1/videos/{pid}/frame-object-range/?start=0&end=2")
        assert range_res.status_code == status.HTTP_200_OK
        assert len(range_res.data["data"]["objects"]) == 2

    def test_frame_object_range_no_fallback_returns_gzip_hex_payload(self):
        pid = self.project.project_id
        res = self.client.get(f"/api/v1/videos/{pid}/frame-object-range-no-fallback/?start=0&end=2")
        assert res.status_code == status.HTTP_200_OK
        raw_bytes = bytes.fromhex(res.data["data"])
        decoded = json.loads(gzip.decompress(raw_bytes).decode("utf-8"))
        assert len(decoded["objects"]) == 2

    def test_frame_timeline_zlib_and_debug_modes(self):
        pid = self.project.project_id
        debug_res = self.client.get(f"/api/v1/videos/{pid}/frame-timeline/?start=0&end=2&object_ids=2,1&debug=true")
        assert debug_res.status_code == status.HTTP_200_OK
        assert "0" in debug_res.data["data"]["f"] or 0 in debug_res.data["data"]["f"]

        bin_res = self.client.get(f"/api/v1/videos/{pid}/frame-timeline/?start=0&end=2&object_ids=2,1")
        assert bin_res.status_code == status.HTTP_200_OK
        payload = json.loads(zlib.decompress(bin_res.content).decode("utf-8"))
        assert "f" in payload

    def test_unique_ids_list_and_detail(self):
        pid = self.project.project_id
        res = self.client.get(f"/api/v1/videos/{pid}/unique-ids/")
        assert res.status_code == status.HTTP_200_OK
        ids = {obj["object_id"] for obj in res.data["data"]["objects"]}
        assert ids == {1, 2}

        detail = self.client.get(f"/api/v1/videos/{pid}/unique-ids/1/?frame=2")
        assert detail.status_code == status.HTTP_200_OK
        assert detail.data["data"]["start_frame"] == 0
        assert detail.data["data"]["end_frame"] == 4
        assert detail.data["data"]["is_inside"] is True

    def test_confusion_store_generate_and_table_endpoint(self):
        # Add 3rd object within crowd radius at frame 0 (CROWD_THRESHOLD=3)
        ObjectTrackFactory(project_id=self.project, object_id=3, start_frame=0, end_frame=1)
        FrameObjectFactory(frame=self.frames[0], object_id=3, coordinates=[[1.0, 2.0]])
        FrameObjectFactory(frame=self.frames[1], object_id=3, coordinates=[[10.0, 2.0]])

        ConfusionStoreService.generate(project_id=self.project.project_id)
        self.project.refresh_from_db()
        assert self.project.confusion_status == "COMPLETED"
        assert FrameConfusion.objects.filter(project=self.project).exists()

        res = self.client.get(f"/api/v1/videos/{self.project.project_id}/confusion-table/?start=0&end=5")
        assert res.status_code == status.HTTP_200_OK
        assert res.data["data"]["total_rows"] >= 1

    def test_clip_and_matching_services_with_injected_repositories(self):
        # Pure DI unit tests (no DB queries needed inside suggestion algorithm)
        samples = [(i, [[float(i), 0.0]]) for i in range(10)]
        # Introduce a movement spike at frame 6
        samples[6] = (6, [[100.0, 0.0]])
        clip_service = TrajectoryClipSuggestionService(repository=_FakeClipRepository(samples))
        clip_result = clip_service.suggest(project_id=1, object_id=1, start_frame=0, end_frame=9, limit=3)
        assert len(clip_result["suggestions"]) >= 1
        assert clip_result["suggestions"][0]["peak_frame"] == 6

        match_service = TrajectoryMatchingService(repository=_FakeMatchingRepository())
        match_result = match_service.suggest(project_id=1, object_id=1, break_start=3, break_end=4, limit=5)
        assert match_result["suggestions"][0]["object_id"] == 2


@pytest.mark.django_db(transaction=True)
def test_object_linking_service_generate_creates_suggestions():
    p = ProjectFactory()
    f = create_project_frames(p, 8)
    ObjectTrackFactory(project_id=p, object_id=1, start_frame=0, end_frame=2)
    ObjectTrackFactory(project_id=p, object_id=2, start_frame=4, end_frame=6)
    for i in [0, 1, 2]:
        FrameObjectFactory(frame=f[i], object_id=1, coordinates=[[10.0 * i, 10.0]])
    for i in [4, 5, 6]:
        FrameObjectFactory(frame=f[i], object_id=2, coordinates=[[10.0 * i, 10.0]])

    ObjectLinkingService.generate(project_id=p.project_id)
    assert ObjectLinkingSuggestion.objects.filter(project=p).exists()
