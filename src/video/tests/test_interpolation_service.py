import pytest
from rest_framework import status
from rest_framework.serializers import ValidationError
from rest_framework.test import APITestCase

from src.video.models import FrameObject
from src.video.services.trajectory_interpolation_service import TrajectoryInterpolationService
from src.video.tests.factories import (
    FrameObjectFactory,
    ObjectTrackFactory,
    ProjectFactory,
    create_project_frames,
)


class TestInterpolateAndGapsAPI(APITestCase):
    """Tests single-trajectory interpolation, gaps, lengths, and next-break APIs."""

    def setUp(self):
        self.project = ProjectFactory()
        self.frames = create_project_frames(self.project, 8)
        ObjectTrackFactory(project_id=self.project, object_id=1, start_frame=0, end_frame=6)
        ObjectTrackFactory(project_id=self.project, object_id=2, start_frame=0, end_frame=2)
        FrameObjectFactory(frame=self.frames[0], object_id=1, coordinates=[[0.0, 0.0]])
        FrameObjectFactory(frame=self.frames[1], object_id=1, coordinates=[[10.0, 10.0]])
        FrameObjectFactory(frame=self.frames[4], object_id=1, coordinates=[[40.0, 80.0]])
        FrameObjectFactory(frame=self.frames[6], object_id=1, coordinates=[[60.0, 120.0]])
        FrameObjectFactory(frame=self.frames[0], object_id=2, coordinates=[[5.0, 5.0]])
        FrameObjectFactory(frame=self.frames[2], object_id=2, coordinates=[[25.0, 25.0]])

    def test_interpolate_coordinates_linear_midpoint(self):
        coords = TrajectoryInterpolationService.interpolate_coordinates(
            [[0.0, 10.0], [20.0, 30.0]],
            [[30.0, 40.0], [50.0, 60.0]],
            total_steps=3,
            current_step=1,
        )
        assert coords == [[10.0, 20.0], [30.0, 40.0]]

    def test_interpolate_coordinates_mismatch_raises(self):
        with pytest.raises(ValidationError):
            TrajectoryInterpolationService.interpolate_coordinates(
                [[0.0, 0.0]],
                [[10.0, 10.0], [20.0, 20.0]],
                total_steps=2,
                current_step=1,
            )

    def test_interpolate_trajectory_range_mode_fills_all_gaps(self):
        url = f"/api/v1/videos/{self.project.project_id}/interpolate-trajectory/"
        response = self.client.post(
            url,
            {"object_id": 1, "start_frame": 0, "end_frame": 6},
            format="json",
        )
        assert response.status_code == status.HTTP_200_OK
        # Gaps: (1->4 => frames 2,3) and (4->6 => frame 5)
        f2 = FrameObject.objects.get(frame=self.frames[2], object_id=1, is_active=True)
        assert f2.is_interpolated is True
        assert f2.coordinates == [[20.0, 33.333333333333336]] or pytest.approx(f2.coordinates[0][0]) == 20.0
        assert FrameObject.objects.filter(frame__project_id=self.project, object_id=1, is_active=True).count() == 7

    def test_trajectory_gaps_returns_sorted_gaps(self):
        url = f"/api/v1/videos/{self.project.project_id}/trajectory-gaps/?object_id=1&min_gap=2"
        response = self.client.get(url)
        assert response.status_code == status.HTTP_200_OK
        gaps = response.data["data"]["gaps"]
        assert len(gaps) == 2
        assert gaps[0] == {"start_frame": 1, "end_frame": 4, "gap": 3}
        assert gaps[1] == {"start_frame": 4, "end_frame": 6, "gap": 2}

    def test_trajectory_lengths_orders_and_filters(self):
        url = f"/api/v1/videos/{self.project.project_id}/trajectory-lengths/?ordering=length_desc&min_length=4"
        response = self.client.get(url)
        assert response.status_code == status.HTTP_200_OK
        trajectories = response.data["data"]["trajectories"]
        assert len(trajectories) == 1
        assert trajectories[0]["object_id"] == 1
        assert trajectories[0]["length"] == 7

    def test_next_break_finds_first_gap_and_returns_none_after_last_gap(self):
        url = f"/api/v1/videos/{self.project.project_id}/next-break/?object_id=1&current_frame=0"
        res1 = self.client.get(url)
        assert res1.status_code == status.HTTP_200_OK
        assert res1.data["data"]["break_start"] == 2
        assert res1.data["data"]["break_end"] == 3

        url_end = f"/api/v1/videos/{self.project.project_id}/next-break/?object_id=1&current_frame=6"
        res2 = self.client.get(url_end)
        assert res2.status_code == status.HTTP_200_OK
        assert res2.data["data"]["break_start"] is None
        assert res2.data["data"]["break_end"] is None
