from django.test import SimpleTestCase

from src.ai_assistant.write.interpolation_adapter import verify_selected_interpolation_result


class InterpolationAdapterTests(SimpleTestCase):
    def test_requires_exact_processed_count_and_no_skips(self):
        result = verify_selected_interpolation_result(
            requested_object_ids=[2, 1],
            result={"total_trajectories_processed": 2, "skipped": []},
        )
        self.assertTrue(result["verified"])
        self.assertEqual(result["processed_object_ids"], [1, 2])

    def test_rejects_skipped_object_even_when_processed_count_matches(self):
        result = verify_selected_interpolation_result(
            requested_object_ids=[1, 2],
            result={
                "total_trajectories_processed": 2,
                "skipped": [{"object_id": 2, "reason": "coordinate_mismatch"}],
            },
        )
        self.assertFalse(result["verified"])
        self.assertEqual(result["skipped_object_ids"], [2])

    def test_rejects_missing_result_evidence(self):
        result = verify_selected_interpolation_result(requested_object_ids=[1], result={"skipped": []})
        self.assertFalse(result["verified"])
