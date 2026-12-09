import pytest
from rest_framework import status
from rest_framework.test import APITestCase

from src.video.models import FrameObject, ObjectTrack
from src.video.services.object_lifecycle_service import ObjectLifecycleService
from src.video.tests.factories import (
    FrameObjectFactory,
    ObjectTrackFactory,
    ProjectFactory,
    create_project_frames,
)
from src.video.tests.helpers import assert_no_duplicate_active_frame_objects


class TestDeleteAndSwapAPI(APITestCase):
    """Tests single/bulk soft deletion, SwapObjectSerializer, and ObjectLifecycleService."""

    def setUp(self):
        self.project = ProjectFactory()
        self.frames = create_project_frames(self.project, 6)
        ObjectTrackFactory(project_id=self.project, object_id=1, start_frame=0, end_frame=4)
        ObjectTrackFactory(project_id=self.project, object_id=2, start_frame=0, end_frame=4)
        for f in range(0, 5):
            FrameObjectFactory(frame=self.frames[f], object_id=1, coordinates=[[float(f), 0.0]])
            FrameObjectFactory(frame=self.frames[f], object_id=2, coordinates=[[float(f), 100.0]])

    def test_single_delete_soft_deletes_frames_and_deactivates_track(self):
        url = f"/api/v1/videos/{self.project.project_id}/objects/delete/?operation_type=single"
        response = self.client.post(
            url,
            {"object_id": 1, "start_frame": 0, "end_frame": 4},
            format="json",
        )
        assert response.status_code == status.HTTP_200_OK
        assert FrameObject.objects.filter(frame__project_id=self.project, object_id=1, is_active=True).count() == 0
        assert FrameObject.objects.filter(frame__project_id=self.project, object_id=1, is_active=False).count() == 5
        assert ObjectTrack.objects.get(project_id=self.project, object_id=1).object_status == 0
        # Object 2 must remain completely untouched.
        assert FrameObject.objects.filter(frame__project_id=self.project, object_id=2, is_active=True).count() == 5

    def test_bulk_delete_deactivates_all_selected_objects(self):
        url = f"/api/v1/videos/{self.project.project_id}/objects/delete/?operation_type=bulk"
        response = self.client.post(url, {"object_ids": [1, 2]}, format="json")
        assert response.status_code == status.HTTP_200_OK
        assert FrameObject.objects.filter(frame__project_id=self.project, is_active=True).count() == 0
        assert ObjectTrack.objects.filter(project_id=self.project, object_status=1).count() == 0

    def test_bulk_delete_invalid_member_returns_400_without_partial_mutation(self):
        url = f"/api/v1/videos/{self.project.project_id}/objects/delete/?operation_type=bulk"
        response = self.client.post(url, {"object_ids": [1, 999]}, format="json")
        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert FrameObject.objects.filter(frame__project_id=self.project, object_id=1, is_active=True).count() == 5
        assert ObjectTrack.objects.get(project_id=self.project, object_id=1).object_status == 1

    def test_swap_objects_swaps_ids_from_current_frame_onward(self):
        url = f"/api/v1/videos/{self.project.project_id}/swap-objects/"
        response = self.client.put(
            url,
            {"object_1_id": 1, "object_2_id": 2, "current_frame": 2},
            format="json",
        )
        assert response.status_code == status.HTTP_200_OK
        assert_no_duplicate_active_frame_objects(self.project)

        # Before frame 2: original coordinates remain
        f1_obj1 = FrameObject.objects.get(frame=self.frames[1], object_id=1, is_active=True)
        assert f1_obj1.coordinates == [[1.0, 0.0]]
        # Frame 2 onward: coordinates swapped
        f3_obj1 = FrameObject.objects.get(frame=self.frames[3], object_id=1, is_active=True)
        f3_obj2 = FrameObject.objects.get(frame=self.frames[3], object_id=2, is_active=True)
        assert f3_obj1.coordinates == [[3.0, 100.0]]
        assert f3_obj2.coordinates == [[3.0, 0.0]]

    def test_object_lifecycle_service_fetch_missing_raises(self):
        with pytest.raises(ObjectTrack.DoesNotExist):
            ObjectLifecycleService.get_active_object(project_id=self.project.project_id, object_id=999)
