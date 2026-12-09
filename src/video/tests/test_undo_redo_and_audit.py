import csv
import io

import pytest
from rest_framework import status
from rest_framework.test import APIClient, APITestCase

from src.video.models import ActivityLog, FrameObject, ObjectTrack, OperationSnapshot
from src.video.services.object_track_rebuild_service import ObjectTrackRebuildService
from src.video.services.undo_redo_service import UndoRedoService
from src.video.tests.factories import (
    FrameObjectFactory,
    ObjectTrackFactory,
    ProjectFactory,
    create_project_frames,
)


def _setup_project_with_two_tracks():
    project = ProjectFactory()
    frames = create_project_frames(project, 8)
    ObjectTrackFactory(project_id=project, object_id=1, start_frame=0, end_frame=4)
    ObjectTrackFactory(project_id=project, object_id=2, start_frame=0, end_frame=4)
    for f in range(0, 5):
        FrameObjectFactory(frame=frames[f], object_id=1, coordinates=[[float(f), 0.0]])
        FrameObjectFactory(frame=frames[f], object_id=2, coordinates=[[float(f), 50.0]])
    return project, frames


@pytest.mark.django_db
@pytest.mark.parametrize(
    "op_name",
    ["delete_single", "delete_bulk", "break_after", "break_before", "clip", "swap", "link", "bulk_link", "overlap"],
)
def test_operation_undo_redo_round_trip(op_name):
    """Verify Initial -> Op -> Undo -> Initial -> Redo -> Post for each supported operation."""
    client = APIClient()
    project, frames = _setup_project_with_two_tracks()
    pid = project.project_id

    if op_name in ("link", "bulk_link"):
        FrameObject.objects.filter(frame__project_id=project, object_id=2, frame__frame_no__lte=1).delete()
        ObjectTrack.objects.filter(project_id=project, object_id=2).update(start_frame=2, end_frame=4)
        FrameObject.objects.filter(frame__project_id=project, object_id=1, frame__frame_no__gte=2).delete()
        ObjectTrack.objects.filter(project_id=project, object_id=1).update(start_frame=0, end_frame=1)

    initial_active = set(
        FrameObject.objects.filter(frame__project_id=project, is_active=True)
        .values_list("frame__frame_no", "object_id")
    )
    initial_tracks = set(
        ObjectTrack.objects.filter(project_id=project)
        .values_list("object_id", "start_frame", "end_frame", "object_status")
    )

    if op_name == "delete_single":
        res = client.post(
            f"/api/v1/videos/{pid}/objects/delete/?operation_type=single",
            {"object_id": 1, "start_frame": 0, "end_frame": 4},
            format="json",
        )
    elif op_name == "delete_bulk":
        res = client.post(
            f"/api/v1/videos/{pid}/objects/delete/?operation_type=bulk",
            {"object_ids": [1, 2]},
            format="json",
        )
    elif op_name == "break_after":
        res = client.post(
            f"/api/v1/videos/{pid}/objects/break/?break_type=after",
            {"object_id": 1, "break_frame": 2},
            format="json",
        )
    elif op_name == "break_before":
        res = client.post(
            f"/api/v1/videos/{pid}/objects/break/?break_type=before",
            {"object_id": 1, "break_frame": 2},
            format="json",
        )
    elif op_name == "clip":
        res = client.post(
            f"/api/v1/videos/{pid}/clip-object/",
            {"object_id": 1, "start_frame": 1, "end_frame": 3},
            format="json",
        )
    elif op_name == "swap":
        res = client.put(
            f"/api/v1/videos/{pid}/swap-objects/",
            {"object_1_id": 1, "object_2_id": 2, "current_frame": 2},
            format="json",
        )
    elif op_name == "link":
        res = client.put(
            f"/api/v1/videos/{pid}/link-objects/",
            {
                "operation": "link",
                "object_1_id": 1,
                "object_1_start": 0,
                "object_1_end": 1,
                "object_2_id": 2,
                "object_2_start": 2,
                "object_2_end": 4,
            },
            format="json",
        )
    elif op_name == "bulk_link":
        res = client.put(
            f"/api/v1/videos/{pid}/link-objects/",
            {
                "operation": "bulk_link",
                "objects": [
                    {"object_id": 1, "start_frame": 0, "end_frame": 1},
                    {"object_id": 2, "start_frame": 2, "end_frame": 4},
                ],
            },
            format="json",
        )
    else:  # overlap
        res = client.put(
            f"/api/v1/videos/{pid}/link-objects/",
            {
                "operation": "overlap",
                "object_1_id": 1,
                "object_1_start": 0,
                "object_1_end": 4,
                "object_2_id": 2,
                "object_2_start": 0,
                "object_2_end": 4,
                "preferred_object": 1,
            },
            format="json",
        )

    assert res.status_code == status.HTTP_200_OK
    assert ActivityLog.objects.filter(project_id=project, is_applied=True).count() == 1
    assert OperationSnapshot.objects.filter(activity__project_id=project).count() == 1

    post_active = set(
        FrameObject.objects.filter(frame__project_id=project, is_active=True)
        .values_list("frame__frame_no", "object_id")
    )
    post_tracks = set(
        ObjectTrack.objects.filter(project_id=project)
        .values_list("object_id", "start_frame", "end_frame", "object_status")
    )

    UndoRedoService.undo(pid)
    assert ActivityLog.objects.filter(project_id=project, is_applied=True).count() == 0
    assert ActivityLog.objects.filter(project_id=project, is_applied=False).count() == 1
    assert (
        set(
            FrameObject.objects.filter(frame__project_id=project, is_active=True)
            .values_list("frame__frame_no", "object_id")
        )
        == initial_active
    )
    assert (
        set(
            ObjectTrack.objects.filter(project_id=project)
            .values_list("object_id", "start_frame", "end_frame", "object_status")
        )
        == initial_tracks
    )

    UndoRedoService.redo(pid)
    assert ActivityLog.objects.filter(project_id=project, is_applied=True).count() == 1
    assert (
        set(
            FrameObject.objects.filter(frame__project_id=project, is_active=True)
            .values_list("frame__frame_no", "object_id")
        )
        == post_active
    )
    assert (
        set(
            ObjectTrack.objects.filter(project_id=project)
            .values_list("object_id", "start_frame", "end_frame", "object_status")
        )
        == post_tracks
    )


class TestUndoRedoAuditAndRebuildAPI(APITestCase):
    """Tests redo stack clearing, activity CSV export, and ObjectTrackRebuildService."""

    def test_new_operation_after_undo_clears_redo_stack(self):
        project, _ = _setup_project_with_two_tracks()
        pid = project.project_id
        self.client.post(
            f"/api/v1/videos/{pid}/objects/delete/?operation_type=single",
            {"object_id": 1, "start_frame": 0, "end_frame": 4},
            format="json",
        )
        UndoRedoService.undo(pid)
        assert ActivityLog.objects.filter(project_id=project, is_applied=False).count() == 1

        self.client.post(
            f"/api/v1/videos/{pid}/objects/delete/?operation_type=single",
            {"object_id": 2, "start_frame": 0, "end_frame": 4},
            format="json",
        )
        assert ActivityLog.objects.filter(project_id=project, is_applied=False).count() == 0
        assert ActivityLog.objects.filter(project_id=project, is_applied=True).count() == 1

    def test_activity_log_csv_export_and_empty_404(self):
        project, _ = _setup_project_with_two_tracks()
        export_url = f"/api/v1/videos/activity/logs/export/?project_id={project.project_id}"
        empty_res = self.client.get(export_url)
        assert empty_res.status_code == status.HTTP_404_NOT_FOUND

        self.client.post(
            f"/api/v1/videos/{project.project_id}/objects/break/?break_type=after",
            {"object_id": 1, "break_frame": 2},
            format="json",
        )
        res = self.client.get(export_url)
        assert res.status_code == status.HTTP_200_OK
        assert "text/csv" in res["Content-Type"]
        rows = list(csv.reader(io.StringIO(res.content.decode("utf-8"))))
        assert rows[0][0] == "Activity ID"
        assert len(rows) == 2

    def test_object_track_rebuild_recomputes_bounds(self):
        project, frames = _setup_project_with_two_tracks()
        FrameObject.objects.filter(frame=frames[0], object_id=1).update(is_active=False)
        count = ObjectTrackRebuildService.rebuild(project_id=project.project_id)
        assert count == 2
        track1 = ObjectTrack.objects.get(project_id=project, object_id=1)
        assert track1.start_frame == 1
        assert track1.end_frame == 4
