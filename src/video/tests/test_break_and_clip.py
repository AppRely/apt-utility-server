from rest_framework import status
from rest_framework.test import APITestCase

from src.video.models import FrameObject, ObjectTrack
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


class TestBreakAndClipAPI(APITestCase):
    """Tests break_before, break_after, and clip operations."""

    def setUp(self):
        self.project = ProjectFactory()
        self.frames = create_project_frames(self.project, 8)
        ObjectTrackFactory(project_id=self.project, object_id=1, start_frame=0, end_frame=5)
        for f in range(0, 6):
            FrameObjectFactory(frame=self.frames[f], object_id=1)

    def test_break_after_splits_tail_to_new_object_id(self):
        url = f"/api/v1/videos/{self.project.project_id}/objects/break/?break_type=after"
        response = self.client.post(url, {"object_id": 1, "break_frame": 3}, format="json")

        assert response.status_code == status.HTTP_200_OK
        data = response.data["data"]
        new_id = data["new_object_id"]
        assert new_id == 2
        assert FrameObject.objects.filter(frame__project_id=self.project, object_id=1, is_active=True).count() == 3
        assert FrameObject.objects.filter(frame__project_id=self.project, object_id=new_id, is_active=True).count() == 3
        assert_no_duplicate_active_frame_objects(self.project)
        assert_track_matches_frames(self.project, 1)
        assert_track_matches_frames(self.project, new_id)

    def test_break_before_splits_head_to_new_object_id(self):
        url = f"/api/v1/videos/{self.project.project_id}/objects/break/?break_type=before"
        response = self.client.post(url, {"object_id": 1, "break_frame": 2}, format="json")

        assert response.status_code == status.HTTP_200_OK
        new_id = response.data["data"]["new_object_id"]
        assert new_id == 2
        assert list(
            FrameObject.objects.filter(frame__project_id=self.project, object_id=new_id, is_active=True)
            .order_by("frame__frame_no")
            .values_list("frame__frame_no", flat=True)
        ) == [0, 1, 2]
        assert list(
            FrameObject.objects.filter(frame__project_id=self.project, object_id=1, is_active=True)
            .order_by("frame__frame_no")
            .values_list("frame__frame_no", flat=True)
        ) == [3, 4, 5]
        assert_track_matches_frames(self.project, 1)
        assert_track_matches_frames(self.project, new_id)

    def test_break_invalid_type_returns_400(self):
        url = f"/api/v1/videos/{self.project.project_id}/objects/break/?break_type=invalid"
        response = self.client.post(url, {"object_id": 1, "break_frame": 2}, format="json")
        assert response.status_code == status.HTTP_400_BAD_REQUEST

    def test_clip_moves_subrange_without_mutating_original_track(self):
        url = f"/api/v1/videos/{self.project.project_id}/clip-object/"
        response = self.client.post(
            url,
            {"object_id": 1, "start_frame": 2, "end_frame": 4},
            format="json",
        )
        assert response.status_code == status.HTTP_200_OK
        assert response.data["status"] == "success"
        new_id = response.data["new_object_id"]
        assert new_id == 2

        orig_track = ObjectTrack.objects.get(project_id=self.project, object_id=1)
        assert orig_track.start_frame == 0
        assert orig_track.end_frame == 5

        clipped_frames = list(
            FrameObject.objects.filter(frame__project_id=self.project, object_id=new_id, is_active=True)
            .order_by("frame__frame_no")
            .values_list("frame__frame_no", flat=True)
        )
        assert clipped_frames == [2, 3, 4]
        assert_track_matches_frames(self.project, new_id)
        assert_no_duplicate_active_frame_objects(self.project)

    def test_clip_out_of_bounds_returns_400(self):
        url = f"/api/v1/videos/{self.project.project_id}/clip-object/"
        response = self.client.post(
            url,
            {"object_id": 1, "start_frame": 2, "end_frame": 7},
            format="json",
        )
        assert response.status_code == status.HTTP_400_BAD_REQUEST
