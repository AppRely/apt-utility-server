from rest_framework import status
from rest_framework.test import APITestCase

from .models import ActivityLog, FrameObject, ObjectTrack, Project, VideoFrame
from .services.undo_redo_service import UndoRedoService


class TestInterpolateAllTrajectoriesAPI(APITestCase):
    """Tests bulk gap interpolation across active trajectories and Undo/Redo."""

    def setUp(self):
        self.project = Project.objects.create(project_name="Test Project")
        self.frames = {
            frame_no: VideoFrame.objects.create(
                project_id=self.project,
                frame_no=frame_no,
            )
            for frame_no in range(6)
        }
        self.url = f"/api/v1/videos/{self.project.project_id}/interpolate-all-trajectories/"

    def test_fills_all_active_gaps_and_supports_single_step_undo_redo(self):
        ObjectTrack.objects.create(
            project_id=self.project,
            object_id=1,
            start_frame=0,
            end_frame=3,
            object_status=1,
        )
        ObjectTrack.objects.create(
            project_id=self.project,
            object_id=2,
            start_frame=1,
            end_frame=4,
            object_status=1,
        )
        # Inactive track should be ignored.
        ObjectTrack.objects.create(
            project_id=self.project,
            object_id=3,
            start_frame=0,
            end_frame=3,
            object_status=0,
        )

        # Object 1: gap at frames 1, 2
        FrameObject.objects.create(
            frame=self.frames[0],
            object_id=1,
            coordinates=[[0.0, 0.0], [10.0, 10.0]],
            confidence=[0.9, 0.8],
            tag=["a"],
            timestamp=1.0,
        )
        FrameObject.objects.create(
            frame=self.frames[3],
            object_id=1,
            coordinates=[[30.0, 60.0], [40.0, 70.0]],
            confidence=[0.9, 0.8],
            tag=["a"],
            timestamp=4.0,
        )

        # Object 2: gap at frames 2, 3
        FrameObject.objects.create(
            frame=self.frames[1],
            object_id=2,
            coordinates=[[10.0, 20.0]],
        )
        FrameObject.objects.create(
            frame=self.frames[4],
            object_id=2,
            coordinates=[[40.0, 50.0]],
        )

        # Inactive object 3: gap should remain untouched
        FrameObject.objects.create(
            frame=self.frames[0],
            object_id=3,
            coordinates=[[0.0, 0.0]],
        )
        FrameObject.objects.create(
            frame=self.frames[3],
            object_id=3,
            coordinates=[[30.0, 30.0]],
        )

        response = self.client.post(self.url, {}, format="json")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["status"], "success")
        data = response.data["data"]
        self.assertTrue(data["success"])
        self.assertEqual(data["total_trajectories_found"], 2)
        self.assertEqual(data["total_trajectories_processed"], 2)
        self.assertEqual(data["total_trajectories_modified"], 2)
        self.assertEqual(data["total_gaps_filled"], 2)
        self.assertEqual(data["total_frames_created"], 4)
        self.assertEqual(data["skipped"], [])

        obj1_f1 = FrameObject.objects.get(frame=self.frames[1], object_id=1, is_active=True)
        self.assertTrue(obj1_f1.is_interpolated)
        self.assertEqual(obj1_f1.coordinates, [[10.0, 20.0], [20.0, 30.0]])
        self.assertEqual(obj1_f1.confidence, [0.9, 0.8])
        self.assertEqual(obj1_f1.tag, ["a"])

        obj2_f2 = FrameObject.objects.get(frame=self.frames[2], object_id=2, is_active=True)
        self.assertTrue(obj2_f2.is_interpolated)
        self.assertEqual(obj2_f2.coordinates, [[20.0, 30.0]])

        self.assertFalse(FrameObject.objects.filter(frame=self.frames[1], object_id=3).exists())
        self.assertEqual(
            ActivityLog.objects.filter(project_id=self.project, operation="interpolate").count(),
            1,
        )

        # Single-step Undo must remove all 4 interpolated frames.
        UndoRedoService.undo(self.project.project_id)
        self.assertEqual(
            FrameObject.objects.filter(
                frame__project_id=self.project,
                is_interpolated=True,
            ).count(),
            0,
        )

        # Single-step Redo must restore all 4 interpolated frames.
        UndoRedoService.redo(self.project.project_id)
        self.assertEqual(
            FrameObject.objects.filter(
                frame__project_id=self.project,
                is_interpolated=True,
            ).count(),
            4,
        )

    def test_no_gaps_is_noop_and_creates_no_activity_log(self):
        ObjectTrack.objects.create(
            project_id=self.project,
            object_id=1,
            start_frame=0,
            end_frame=1,
            object_status=1,
        )
        FrameObject.objects.create(frame=self.frames[0], object_id=1, coordinates=[[1.0, 1.0]])
        FrameObject.objects.create(frame=self.frames[1], object_id=1, coordinates=[[2.0, 2.0]])

        response = self.client.post(self.url, {}, format="json")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        data = response.data["data"]
        self.assertEqual(data["total_trajectories_found"], 1)
        self.assertEqual(data["total_trajectories_modified"], 0)
        self.assertEqual(data["total_gaps_filled"], 0)
        self.assertEqual(data["total_frames_created"], 0)
        self.assertEqual(ActivityLog.objects.count(), 0)

    def test_skips_coordinate_mismatch_and_missing_video_frame_without_partial_fill(self):
        # Delete frame 4 so track 3 (gap 3 -> 5) has frame 4 missing while frame 4 is absent.
        self.frames[4].delete()

        ObjectTrack.objects.create(project_id=self.project, object_id=1, start_frame=0, end_frame=2, object_status=1)
        ObjectTrack.objects.create(project_id=self.project, object_id=2, start_frame=0, end_frame=2, object_status=1)
        ObjectTrack.objects.create(project_id=self.project, object_id=3, start_frame=2, end_frame=5, object_status=1)

        # Object 1: valid gap 0 -> 2
        FrameObject.objects.create(frame=self.frames[0], object_id=1, coordinates=[[0.0, 0.0]])
        FrameObject.objects.create(frame=self.frames[2], object_id=1, coordinates=[[20.0, 20.0]])

        # Object 2: mismatched coordinate length 0 -> 2
        FrameObject.objects.create(frame=self.frames[0], object_id=2, coordinates=[[0.0, 0.0]])
        FrameObject.objects.create(frame=self.frames[2], object_id=2, coordinates=[[10.0, 10.0], [20.0, 20.0]])

        # Object 3: gap 2 -> 5, frame 3 exists but frame 4 is missing -> must NOT partially create frame 3
        FrameObject.objects.create(frame=self.frames[2], object_id=3, coordinates=[[0.0, 0.0]])
        FrameObject.objects.create(frame=self.frames[5], object_id=3, coordinates=[[30.0, 30.0]])

        response = self.client.post(self.url, {}, format="json")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        data = response.data["data"]
        self.assertEqual(data["total_trajectories_modified"], 1)
        self.assertEqual(data["total_gaps_filled"], 1)
        self.assertEqual(data["total_frames_created"], 1)
        self.assertFalse(FrameObject.objects.filter(frame=self.frames[3], object_id=3).exists())
        reasons = {(item["object_id"], item["reason"]) for item in data["skipped"]}
        self.assertEqual(reasons, {(2, "coordinate_mismatch"), (3, "missing_video_frame")})

    def test_optional_object_ids_filters_target_trajectories(self):
        ObjectTrack.objects.create(project_id=self.project, object_id=1, start_frame=0, end_frame=2, object_status=1)
        ObjectTrack.objects.create(project_id=self.project, object_id=2, start_frame=0, end_frame=2, object_status=1)
        FrameObject.objects.create(frame=self.frames[0], object_id=1, coordinates=[[0.0, 0.0]])
        FrameObject.objects.create(frame=self.frames[2], object_id=1, coordinates=[[20.0, 20.0]])
        FrameObject.objects.create(frame=self.frames[0], object_id=2, coordinates=[[0.0, 0.0]])
        FrameObject.objects.create(frame=self.frames[2], object_id=2, coordinates=[[20.0, 20.0]])

        response = self.client.post(self.url, {"object_ids": [1]}, format="json")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        data = response.data["data"]
        self.assertEqual(data["total_trajectories_found"], 1)
        self.assertEqual(data["total_frames_created"], 1)
        self.assertFalse(FrameObject.objects.filter(frame=self.frames[1], object_id=2).exists())

    def test_invalid_project_returns_400(self):
        response = self.client.post("/api/v1/videos/999999/interpolate-all-trajectories/", {}, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
