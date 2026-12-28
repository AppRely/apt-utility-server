from django.test import override_settings
from rest_framework import status
from rest_framework.test import APITestCase

from src.video.models import ActivityLog, FrameObject, ObjectTrack, OperationSnapshot, Project, VideoFrame
from src.video.services.undo_redo_service import UndoRedoService


class TestTrajectoryAnalysisAPIs(APITestCase):
    def setUp(self):
        self.project = Project.objects.create(project_name="Analysis")
        self.frames = {n: VideoFrame.objects.create(project_id=self.project, frame_no=n) for n in range(8)}

    def add(self, frame, object_id, point):
        FrameObject.objects.create(frame=self.frames[frame], object_id=object_id, coordinates=[point])

    def test_project_gaps_summary_and_truncation(self):
        self.add(0, 0, [0, 0]); self.add(3, 0, [3, 0])
        self.add(0, 1, [0, 0]); self.add(2, 1, [2, 0])
        response = self.client.get(f"/api/v1/videos/{self.project.pk}/trajectory-gaps/project/?limit=1")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        data = response.data["data"]
        self.assertEqual(data["total_objects"], 2)
        self.assertEqual(data["objects_with_gaps"], 2)
        self.assertEqual(data["returned_count"], 1)
        self.assertTrue(data["truncated"])
        self.assertEqual(data["objects"][0]["total_missing_frames"], 2)

    def test_next_link_boundaries_and_zero_object_id(self):
        self.add(0, 0, [0, 0]); self.add(5, 2, [100, 0]); self.add(6, 2, [100, 1]); self.add(4, 3, [101, 0])
        response = self.client.get(f"/api/v1/videos/{self.project.pk}/next-link-candidates/?object_id=0&max_distance=100")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        candidates = response.data["data"]["candidates"]
        self.assertEqual([item["object_id"] for item in candidates], [3, 2])
        self.assertEqual(len([item for item in candidates if item["object_id"] == 2]), 1)

    def test_next_link_empty_result_and_invalid_object(self):
        self.add(0, 0, [0, 0])
        response = self.client.get(f"/api/v1/videos/{self.project.pk}/next-link-candidates/?object_id=0")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["data"]["candidates"], [])
        response = self.client.get(f"/api/v1/videos/{self.project.pk}/next-link-candidates/?object_id=9")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)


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
        activity = ActivityLog.objects.get(
            project_id=self.project,
            operation="interpolate_all",
        )
        self.assertTrue(activity.is_applied)
        self.assertEqual(activity.objects_data["mode"], "all_trajectories")
        self.assertEqual(activity.objects_data["object_ids"], [1, 2])
        self.assertEqual(
            activity.objects_data["objects"],
            [
                {
                    "object_id": 1,
                    "start_frame": 0,
                    "end_frame": 3,
                    "gaps_filled": 1,
                    "frames_created": 2,
                },
                {
                    "object_id": 2,
                    "start_frame": 1,
                    "end_frame": 4,
                    "gaps_filled": 1,
                    "frames_created": 2,
                },
            ],
        )

        logs_url = f"/api/v1/videos/activity/logs/?video_id={self.project.project_id}"
        logs_res = self.client.get(logs_url)
        self.assertEqual(logs_res.status_code, status.HTTP_200_OK)
        self.assertEqual(logs_res.data["data"]["total_undo_can_perform"], 1)
        self.assertEqual(logs_res.data["data"]["total_redo_can_perform"], 0)
        self.assertEqual(len(logs_res.data["data"]["logs"]), 1)
        self.assertEqual(logs_res.data["data"]["logs"][0]["operation"], "interpolate_all")

        # Single-step Undo must remove all 4 interpolated frames across both trajectories.
        UndoRedoService.undo(self.project.project_id)
        activity.refresh_from_db()
        self.assertFalse(activity.is_applied)
        self.assertEqual(
            FrameObject.objects.filter(
                frame__project_id=self.project,
                is_interpolated=True,
            ).count(),
            0,
        )
        logs_after_undo = self.client.get(logs_url)
        self.assertEqual(logs_after_undo.data["data"]["total_undo_can_perform"], 0)
        self.assertEqual(logs_after_undo.data["data"]["total_redo_can_perform"], 1)
        self.assertEqual(logs_after_undo.data["data"]["logs"], [])

        # Single-step Redo must restore all 4 interpolated frames across both trajectories.
        UndoRedoService.redo(self.project.project_id)
        activity.refresh_from_db()
        self.assertTrue(activity.is_applied)
        self.assertEqual(
            FrameObject.objects.filter(
                frame__project_id=self.project,
                is_interpolated=True,
            ).count(),
            4,
        )
        logs_after_redo = self.client.get(logs_url)
        self.assertEqual(logs_after_redo.data["data"]["total_undo_can_perform"], 1)
        self.assertEqual(logs_after_redo.data["data"]["total_redo_can_perform"], 0)
        self.assertEqual(len(logs_after_redo.data["data"]["logs"]), 1)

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

    def test_legacy_interpolate_all_activity_supports_undo_redo(self):
        fo1 = FrameObject.objects.create(
            frame=self.frames[1],
            object_id=1,
            coordinates=[[10.0, 10.0]],
            is_interpolated=True,
        )
        fo2 = FrameObject.objects.create(
            frame=self.frames[2],
            object_id=2,
            coordinates=[[20.0, 20.0]],
            is_interpolated=True,
        )
        legacy_log = ActivityLog.objects.create(
            project_id=self.project,
            operation="interpolate",
            is_applied=True,
            objects_data={
                "mode": "all_trajectories",
                "object_ids": [1, 2],
                "total_gaps_filled": 2,
                "total_frames_created": 2,
            },
        )
        OperationSnapshot.objects.create(
            activity=legacy_log,
            before_state={"ObjectTrack": {"created": [], "deleted": [], "updated": []}},
            after_state={
                "FrameObject": {
                    "created": list(FrameObject.objects.filter(pk__in=[fo1.pk, fo2.pk]).values()),
                    "deleted": [],
                    "updated": [],
                },
                "ObjectTrack": {"created": [], "deleted": [], "updated": []},
            },
        )

        UndoRedoService.undo(self.project.project_id)
        self.assertEqual(FrameObject.objects.filter(pk__in=[fo1.pk, fo2.pk]).count(), 0)

        UndoRedoService.redo(self.project.project_id)
        self.assertEqual(FrameObject.objects.filter(pk__in=[fo1.pk, fo2.pk]).count(), 2)

    @override_settings(VIDEO_OPERATION_BATCH_SIZE=2)
    def test_chunked_snapshot_and_soft_deleted_frame_preservation(self):
        ObjectTrack.objects.create(project_id=self.project, object_id=1, start_frame=0, end_frame=4, object_status=1)
        ObjectTrack.objects.create(project_id=self.project, object_id=2, start_frame=0, end_frame=2, object_status=1)

        FrameObject.objects.create(frame=self.frames[0], object_id=1, coordinates=[[0.0, 0.0]])
        soft_deleted = FrameObject.objects.create(
            frame=self.frames[1],
            object_id=1,
            coordinates=[[99.0, 99.0]],
            is_active=False,
        )
        FrameObject.objects.create(frame=self.frames[4], object_id=1, coordinates=[[40.0, 40.0]])
        FrameObject.objects.create(frame=self.frames[0], object_id=2, coordinates=[[0.0, 0.0]])
        FrameObject.objects.create(frame=self.frames[2], object_id=2, coordinates=[[20.0, 20.0]])

        response = self.client.post(self.url, {}, format="json")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["data"]["total_frames_created"], 4)

        snapshot = OperationSnapshot.objects.get(activity__project_id=self.project)
        self.assertEqual(len(snapshot.after_state["FrameObject"]["created"]), 4)

        UndoRedoService.undo(self.project.project_id)
        self.assertEqual(
            FrameObject.objects.filter(frame__project_id=self.project, is_interpolated=True).count(),
            0,
        )
        self.assertTrue(FrameObject.objects.filter(pk=soft_deleted.pk, is_active=False).exists())

        # No-op run after Undo must not clear the unapplied redo snapshot.
        noop_res = self.client.post(
            self.url,
            {"object_ids": [999]},
            format="json",
        )
        self.assertEqual(noop_res.status_code, status.HTTP_200_OK)
        self.assertEqual(
            ActivityLog.objects.filter(project_id=self.project, is_applied=False).count(),
            1,
        )
