from unittest.mock import patch

from django.test import SimpleTestCase
from rest_framework.exceptions import ValidationError

from src.ai_assistant.write.previews import prepare_interpolation_preview, prepare_link_preview


class WritePreviewTests(SimpleTestCase):
    @patch("src.ai_assistant.write.previews.validate_project_context")
    @patch("src.ai_assistant.write.previews.LinkObjectSerializer")
    def test_link_preview_validates_without_executing_service(self, serializer_class, context):
        context.return_value.project.project_id = 7
        serializer_class.return_value.validated_data = {
            "operation": "link",
            "object_1_id": 1,
            "object_1_start": 0,
            "object_1_end": 10,
            "object_2_id": 2,
            "object_2_start": 11,
            "object_2_end": 20,
        }

        result = prepare_link_preview(project_id=7, payload={"operation": "link"})

        self.assertEqual(result["action_kind"], "link")
        self.assertTrue(result["mutates_data"])
        serializer_class.return_value.is_valid.assert_called_once_with(raise_exception=True)

    @patch("src.ai_assistant.write.previews.validate_project_context")
    @patch("src.ai_assistant.write.previews.InterpolateAllTrajectoriesSerializer")
    @patch("src.ai_assistant.write.previews.ProjectTrajectoryGapService.find")
    def test_all_interpolation_preview_uses_read_only_gap_service(self, find, serializer_class, context):
        context.return_value.project.project_id = 7
        serializer_class.return_value.validated_data = {}
        find.return_value = {"objects": [{"object_id": 1, "gaps": [{"gap": 3}]}]}

        result = prepare_interpolation_preview(project_id=7)

        self.assertEqual(result["gap_count"], 1)
        self.assertEqual(result["object_ids"], None)
        find.assert_called_once_with(project_id=7)

    @patch("src.ai_assistant.write.previews.validate_project_context")
    @patch("src.ai_assistant.write.previews.InterpolateAllTrajectoriesSerializer")
    @patch("src.ai_assistant.write.previews.TrajectoryGapService.find")
    @patch("src.ai_assistant.write.previews.ObjectTrack.objects")
    def test_selected_interpolation_preview_derives_active_bounds(self, objects, find, serializer_class, context):
        context.return_value.project.project_id = 7
        serializer_class.return_value.validated_data = {"object_ids": [0]}
        objects.filter.return_value.first.return_value = type("Track", (), {"start_frame": 3, "end_frame": 20})()
        find.return_value = {"gaps": [{"start_frame": 5, "end_frame": 8, "gap": 3}], "largest_gap": {"gap": 3}}

        result = prepare_interpolation_preview(project_id=7, object_ids=[0])

        self.assertEqual(result["gaps"][0]["start_frame"], 3)
        self.assertEqual(result["gaps"][0]["end_frame"], 20)

    def test_non_object_link_payload_is_rejected(self):
        with patch("src.ai_assistant.write.previews.validate_project_context") as context:
            context.return_value.project.project_id = 7
            with self.assertRaises(ValidationError):
                prepare_link_preview(project_id=7, payload=[])

    @patch("src.ai_assistant.write.previews.validate_project_context")
    @patch("src.ai_assistant.write.previews.InterpolateAllTrajectoriesSerializer")
    def test_empty_selected_object_list_is_rejected_by_serializer(self, serializer_class, context):
        context.return_value.project.project_id = 7
        serializer_class.return_value.is_valid.side_effect = ValidationError("object_ids cannot be empty")

        with self.assertRaises(ValidationError):
            prepare_interpolation_preview(project_id=7, object_ids=[])
