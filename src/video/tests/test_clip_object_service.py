import pytest
from rest_framework import status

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


@pytest.mark.django_db
class TestClipObjectService:
    def _create_track(self):
        project = ProjectFactory()
        frames = create_project_frames(project, 8)
        ObjectTrackFactory(project_id=project, object_id=1, start_frame=0, end_frame=5)
        for f in range(0, 6):
            FrameObjectFactory(frame=frames[f], object_id=1)
        return project

    def test_clip_moves_subrange_without_mutating_original_track(self, api_client):
        project = self._create_track()
        url = f"/api/v1/videos/{project.project_id}/clip-object/"
        response = api_client.post(
            url,
            {"object_id": 1, "start_frame": 2, "end_frame": 4},
            format="json",
        )
        assert response.status_code == status.HTTP_200_OK
        assert response.data["status"] == "success"
        new_id = response.data["new_object_id"]
        assert new_id == 2

        orig_track = ObjectTrack.objects.get(project_id=project, object_id=1)
        assert orig_track.start_frame == 0
        assert orig_track.end_frame == 5

        clipped_frames = list(
            FrameObject.objects.filter(frame__project_id=project, object_id=new_id, is_active=True)
            .order_by("frame__frame_no")
            .values_list("frame__frame_no", flat=True)
        )
        assert clipped_frames == [2, 3, 4]
        assert_track_matches_frames(project, new_id)
        assert_no_duplicate_active_frame_objects(project)

    def test_clip_out_of_bounds_returns_400(self, api_client):
        project = self._create_track()
        url = f"/api/v1/videos/{project.project_id}/clip-object/"
        response = api_client.post(
            url,
            {"object_id": 1, "start_frame": 2, "end_frame": 7},
            format="json",
        )
        assert response.status_code == status.HTTP_400_BAD_REQUEST
