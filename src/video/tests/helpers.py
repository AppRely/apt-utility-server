"""Reusable trajectory and database state-invariant assertions for video tests."""

from django.db.models import Count

from src.video.models import FrameObject, ObjectTrack, Project


def assert_no_duplicate_active_frame_objects(project: Project) -> None:
    """Ensure no active (frame_id, object_id) pair has duplicate active FrameObject rows."""
    dupes = (
        FrameObject.objects.filter(frame__project_id=project, is_active=True)
        .values("frame_id", "object_id")
        .annotate(row_count=Count("id"))
        .filter(row_count__gt=1)
    )
    assert list(dupes) == [], f"Duplicate active FrameObject rows found: {list(dupes)}"


def assert_track_matches_frames(project: Project, object_id: int) -> None:
    """Ensure an active ObjectTrack's start/end bounds match its active FrameObject frames."""
    track = ObjectTrack.objects.get(project_id=project, object_id=object_id, object_status=1)
    frame_nos = list(
        FrameObject.objects.filter(
            frame__project_id=project,
            object_id=object_id,
            is_active=True,
        )
        .order_by("frame__frame_no")
        .values_list("frame__frame_no", flat=True)
    )
    assert frame_nos, f"Active track {object_id} has no active FrameObject rows"
    assert track.start_frame == frame_nos[0]
    assert track.end_frame == frame_nos[-1]


def assert_inactive_tracks_untouched(project: Project, inactive_object_ids: list[int]) -> None:
    """Ensure inactive tracks remain object_status=0 and no active frames were created for them."""
    for object_id in inactive_object_ids:
        assert ObjectTrack.objects.filter(
            project_id=project,
            object_id=object_id,
            object_status=0,
        ).exists()
        assert not ObjectTrack.objects.filter(
            project_id=project,
            object_id=object_id,
            object_status=1,
        ).exists()
