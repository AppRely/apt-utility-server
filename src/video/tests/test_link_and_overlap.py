import pytest
from rest_framework import status
from rest_framework.serializers import ValidationError
from rest_framework.test import APITestCase

from src.video.models import ActivityLog, FrameObject, ObjectTrack
from src.video.services.link_object_service import BulkLinkOverlapError, LinkObjectService
from src.video.tests.factories import (
    FrameObjectFactory,
    ObjectTrackFactory,
    ProjectFactory,
    create_project_frames,
)
from src.video.tests.helpers import (
    assert_no_duplicate_active_frame_objects,
    assert_track_matches_frames,
)


class TestLinkAndOverlapAPI(APITestCase):
    """Tests normal link, bulk link, overlap merge, and partial-failure rollback."""

    def setUp(self):
        self.project = ProjectFactory()
        self.frames = create_project_frames(self.project, 10)
        self.url = f"/api/v1/videos/{self.project.project_id}/link-objects/"

    def test_normal_link_reassigns_frames_and_deactivates_target_track(self):
        ObjectTrackFactory(project_id=self.project, object_id=1, start_frame=0, end_frame=2)
        ObjectTrackFactory(project_id=self.project, object_id=2, start_frame=3, end_frame=5)
        for f in range(0, 3):
            FrameObjectFactory(frame=self.frames[f], object_id=1)
        for f in range(3, 6):
            FrameObjectFactory(frame=self.frames[f], object_id=2)

        response = self.client.put(
            self.url,
            {
                "operation": "link",
                "object_1_id": 1,
                "object_1_start": 0,
                "object_1_end": 2,
                "object_2_id": 2,
                "object_2_start": 3,
                "object_2_end": 5,
            },
            format="json",
        )
        assert response.status_code == status.HTTP_200_OK
        assert response.data["status"] == "success"

        assert FrameObject.objects.filter(frame__project_id=self.project, object_id=1, is_active=True).count() == 6
        assert FrameObject.objects.filter(frame__project_id=self.project, object_id=2, is_active=True).count() == 0
        assert ObjectTrack.objects.get(project_id=self.project, object_id=2).object_status == 0
        assert_no_duplicate_active_frame_objects(self.project)
        assert_track_matches_frames(self.project, 1)

    def test_bulk_link_merges_multiple_objects_into_master(self):
        ObjectTrackFactory(project_id=self.project, object_id=1, start_frame=0, end_frame=1)
        ObjectTrackFactory(project_id=self.project, object_id=2, start_frame=2, end_frame=3)
        ObjectTrackFactory(project_id=self.project, object_id=3, start_frame=4, end_frame=5)
        for obj_id, rng in [(1, (0, 1)), (2, (2, 3)), (3, (4, 5))]:
            for f in range(rng[0], rng[1] + 1):
                FrameObjectFactory(frame=self.frames[f], object_id=obj_id)

        response = self.client.put(
            self.url,
            {
                "operation": "bulk_link",
                "objects": [
                    {"object_id": 1, "start_frame": 0, "end_frame": 1},
                    {"object_id": 2, "start_frame": 2, "end_frame": 3},
                    {"object_id": 3, "start_frame": 4, "end_frame": 5},
                ],
            },
            format="json",
        )
        assert response.status_code == status.HTTP_200_OK
        data = response.data["data"]
        assert data["master_object_id"] == 1
        assert set(data["merged_object_ids"]) == {2, 3}
        assert FrameObject.objects.filter(frame__project_id=self.project, object_id=1, is_active=True).count() == 6
        assert_no_duplicate_active_frame_objects(self.project)
        assert_track_matches_frames(self.project, 1)

    def test_bulk_link_partial_failure_on_overlap_rolls_back_atomically(self):
        ObjectTrackFactory(project_id=self.project, object_id=1, start_frame=0, end_frame=2)
        ObjectTrackFactory(project_id=self.project, object_id=2, start_frame=3, end_frame=4)
        ObjectTrackFactory(project_id=self.project, object_id=3, start_frame=2, end_frame=5)
        for f in [0, 1, 2]:
            FrameObjectFactory(frame=self.frames[f], object_id=1)
        for f in [3, 4]:
            FrameObjectFactory(frame=self.frames[f], object_id=2)
        for f in [2, 5]:
            FrameObjectFactory(frame=self.frames[f], object_id=3)

        with pytest.raises(BulkLinkOverlapError) as exc_info:
            LinkObjectService.execute(
                project_id=self.project.project_id,
                operation="bulk_link",
                objects=[
                    {"object_id": 1, "start_frame": 0, "end_frame": 2},
                    {"object_id": 2, "start_frame": 3, "end_frame": 4},
                    {"object_id": 3, "start_frame": 2, "end_frame": 5},
                ],
            )
        assert exc_info.value.payload["overlaps"]

        # Object 2 must NOT have been merged when Object 3 failed validation.
        assert ObjectTrack.objects.get(project_id=self.project, object_id=2).object_status == 1
        assert FrameObject.objects.filter(frame__project_id=self.project, object_id=2, is_active=True).count() == 2
        assert ActivityLog.objects.filter(project_id=self.project).count() == 0

    def test_overlap_link_keeps_preferred_and_removes_colliding_loser_frames(self):
        ObjectTrackFactory(project_id=self.project, object_id=1, start_frame=0, end_frame=3)
        ObjectTrackFactory(project_id=self.project, object_id=2, start_frame=2, end_frame=5)
        for f in [0, 1, 2, 3]:
            FrameObjectFactory(frame=self.frames[f], object_id=1)
        for f in [2, 3, 4, 5]:
            FrameObjectFactory(frame=self.frames[f], object_id=2)

        response = self.client.put(
            self.url,
            {
                "operation": "overlap",
                "object_1_id": 1,
                "object_1_start": 0,
                "object_1_end": 3,
                "object_2_id": 2,
                "object_2_start": 2,
                "object_2_end": 5,
                "preferred_object": 1,
            },
            format="json",
        )
        assert response.status_code == status.HTTP_200_OK
        assert FrameObject.objects.filter(frame__project_id=self.project, object_id=1, is_active=True).count() == 6
        assert_no_duplicate_active_frame_objects(self.project)
        assert_track_matches_frames(self.project, 1)

    def test_invalid_project_raises_validation_error(self):
        with pytest.raises(ValidationError):
            LinkObjectService.execute(project_id=999999, operation="link")
