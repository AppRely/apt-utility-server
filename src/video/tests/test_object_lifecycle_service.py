import pytest

from src.video.models import ObjectTrack
from src.video.services.object_lifecycle_service import ObjectLifecycleService
from src.video.tests.factories import (
    FrameObjectFactory,
    ObjectTrackFactory,
    ProjectFactory,
    VideoFrameFactory,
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
