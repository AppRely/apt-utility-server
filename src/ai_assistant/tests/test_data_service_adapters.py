from unittest.mock import patch

from django.test import SimpleTestCase
from rest_framework.exceptions import ValidationError

from src.ai_assistant.tools import data_service_adapters as adapters


class DataServiceAdapterTests(SimpleTestCase):
    @patch("src.ai_assistant.tools.data_service_adapters.validate_project_context")
    @patch("src.ai_assistant.tools.data_service_adapters.UniqueIdsService.fetch")
    def test_object_count_uses_unique_ids_service(self, fetch, context):
        fetch.return_value = {"project_id": 7, "objects": [{"object_id": 1}, {"object_id": 2}]}

        result = adapters.get_project_object_count(project_id=7)

        self.assertEqual(result["object_count"], 2)
        fetch.assert_called_once_with(project_id=7)
        context.assert_called_once_with(7)

    @patch("src.ai_assistant.tools.data_service_adapters.validate_project_context")
    @patch("src.ai_assistant.tools.data_service_adapters.ProjectTrajectoryGapService.find")
    def test_project_gaps_use_existing_project_service(self, find, context):
        find.return_value = {"project_id": 7, "objects": []}

        adapters.find_project_trajectory_gaps(project_id=7, min_gap=2, limit=20)

        find.assert_called_once_with(project_id=7, min_gap=2, limit=20)
        context.assert_called_once_with(7)

    @patch("src.ai_assistant.tools.data_service_adapters.validate_project_context")
    @patch("src.ai_assistant.tools.data_service_adapters.TrajectoryLengthService.list")
    def test_trajectory_lengths_apply_adapter_limit(self, list_service, context):
        list_service.return_value = {"project_id": 7, "trajectories": [{"object_id": i} for i in range(5)]}

        result = adapters.get_trajectory_lengths(project_id=7, limit=2)

        self.assertEqual(result["returned_count"], 2)
        self.assertTrue(result["truncated"])
        self.assertEqual(len(result["trajectories"]), 2)

    @patch("src.ai_assistant.tools.data_service_adapters.validate_project_context")
    def test_frame_range_cannot_exceed_900(self, context):
        with self.assertRaises(ValidationError):
            adapters.get_frame_objects(project_id=7, start_frame=0, end_frame=900)

    @patch("src.ai_assistant.tools.data_service_adapters.validate_project_context")
    @patch("src.ai_assistant.tools.data_service_adapters.FrameObjectRangeService.fetch")
    def test_frame_objects_use_direct_service_and_filter(self, fetch, context):
        fetch.return_value = [
            {"object_id": 1, "frames": []},
            {"object_id": 2, "frames": []},
        ]

        result = adapters.get_frame_objects(project_id=7, start_frame=0, end_frame=899, object_id=2)

        self.assertEqual(result["objects"], [{"object_id": 2, "frames": []}])
        fetch.assert_called_once_with(7, 0, 899)
        context.assert_called_once_with(7, 2)

    @patch("src.ai_assistant.tools.data_service_adapters.validate_project_context")
    @patch("src.ai_assistant.tools.data_service_adapters.NextLinkCandidateService.find")
    def test_next_link_candidates_validate_and_delegate(self, find, context):
        find.return_value = {"project_id": 7, "candidates": []}

        adapters.get_next_link_candidates(project_id=7, object_id=0)

        context.assert_called_once_with(7, 0)
        find.assert_called_once()
