import pytest
from rest_framework import status

from src.video.models import FrameObject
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


@pytest.mark.django_db
class TestBreakObjectService:
    def _create_track(self):
        project = ProjectFactory()
        frames = create_project_frames(project, 8)
        ObjectTrackFactory(project_id=project, object_id=1, start_frame=0, end_frame=5)
        for f in range(0, 6):
            FrameObjectFactory(frame=frames[f], object_id=1)
        return project

    def test_break_after_splits_tail_to_new_object_id(self, api_client):
        project = self._create_track()
        url = f"/api/v1/videos/{project.project_id}/objects/break/?break_type=after"
        response = api_client.post(url, {"object_id": 1, "break_frame": 3}, format="json")

        assert response.status_code == status.HTTP_200_OK
        new_id = response.data["data"]["new_object_id"]
        assert new_id == 2
        assert FrameObject.objects.filter(frame__project_id=project, object_id=1, is_active=True).count() == 3
        assert FrameObject.objects.filter(frame__project_id=project, object_id=new_id, is_active=True).count() == 3
        assert_no_duplicate_active_frame_objects(project)
        assert_track_matches_frames(project, 1)
        assert_track_matches_frames(project, new_id)

    def test_break_before_splits_head_to_new_object_id(self, api_client):
        project = self._create_track()
        url = f"/api/v1/videos/{project.project_id}/objects/break/?break_type=before"
        response = api_client.post(url, {"object_id": 1, "break_frame": 2}, format="json")

        assert response.status_code == status.HTTP_200_OK
        new_id = response.data["data"]["new_object_id"]
        assert new_id == 2
        assert list(
            FrameObject.objects.filter(frame__project_id=project, object_id=new_id, is_active=True)
            .order_by("frame__frame_no")
            .values_list("frame__frame_no", flat=True)
        ) == [0, 1, 2]
        assert list(
            FrameObject.objects.filter(frame__project_id=project, object_id=1, is_active=True)
            .order_by("frame__frame_no")
            .values_list("frame__frame_no", flat=True)
        ) == [3, 4, 5]
        assert_track_matches_frames(project, 1)
        assert_track_matches_frames(project, new_id)

    def test_break_invalid_type_returns_400(self, api_client):
        project = self._create_track()
        url = f"/api/v1/videos/{project.project_id}/objects/break/?break_type=invalid"
        response = api_client.post(url, {"object_id": 1, "break_frame": 2}, format="json")
        assert response.status_code == status.HTTP_400_BAD_REQUEST
