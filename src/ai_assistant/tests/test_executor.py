from unittest.mock import Mock, patch

from django.test import SimpleTestCase

from src.ai_assistant.write.executor import cancel_confirmed, execute_confirmed


class ExecutorTests(SimpleTestCase):
    def test_unclaimed_confirmation_never_executes(self):
        state = Mock()
        state.claim.return_value = None
        with patch("src.ai_assistant.write.executor.LinkObjectService.execute") as execute:
            result = execute_confirmed("id", state=state)
        self.assertFalse(result["success"])
        execute.assert_not_called()

    @patch("src.ai_assistant.write.executor.get_unique_ids")
    @patch("src.ai_assistant.write.executor._verify_link")
    @patch("src.ai_assistant.write.executor.validate_project_context")
    @patch("src.ai_assistant.write.executor.LinkObjectService.execute")
    @patch("src.ai_assistant.write.executor.WriteExecution.objects.get_or_create")
    def test_claimed_link_executes_stored_payload_and_finishes(self, durable, execute, validate, verify, unique_ids):
        state = Mock()
        state.claim.return_value = {
            "action_kind": "link",
            "payload": {"project_id": 7, "operation": "link", "object_1_id": 1, "object_2_id": 2},
        }
        durable.return_value = (Mock(status="PENDING"), True)
        execute.return_value = {"status": "success"}
        verify.return_value = {"verified": True}
        unique_ids.return_value = {"objects": [{"object_id": 1}]}

        result = execute_confirmed("id", state=state)

        self.assertTrue(result["success"])
        execute.assert_called_once_with(project_id=7, operation="link", object_1_id=1, object_2_id=2)
        state.finish.assert_called_once_with("id", "COMPLETED")

    @patch("src.ai_assistant.write.executor._verify_interpolation")
    @patch("src.ai_assistant.write.executor.validate_project_context")
    @patch("src.ai_assistant.write.executor.TrajectoryInterpolationService.interpolate_all")
    @patch("src.ai_assistant.write.executor.ObjectTrack.objects")
    @patch("src.ai_assistant.write.executor.WriteExecution.objects.get_or_create")
    def test_claimed_interpolation_executes_existing_service(self, durable, objects, interpolate, validate, verify):
        state = Mock()
        state.claim.return_value = {"action_kind": "interpolation", "payload": {"project_id": 7, "object_ids": [1]}}
        durable.return_value = (Mock(status="PENDING"), True)
        objects.filter.return_value.values_list.return_value = [1]
        interpolate.return_value = {"success": True}
        verify.return_value = {"verified": True, "remaining_gaps": []}

        result = execute_confirmed("id", state=state)

        self.assertTrue(result["success"])
        interpolate.assert_called_once_with(project_id=7, object_ids=[1])
        state.finish.assert_called_once_with("id", "COMPLETED")

    def test_cancel_delegates_to_confirmation_state(self):
        state = Mock()
        state.cancel.return_value = {"action_kind": "link"}

        result = cancel_confirmed("id", state=state)

        self.assertTrue(result["success"])
        self.assertEqual(result["status"], "CANCELLED")

    @patch("src.ai_assistant.write.executor.LinkObjectService.execute")
    @patch("src.ai_assistant.write.executor.WriteExecution.objects.get_or_create")
    def test_service_failure_is_safe_and_marks_failed(self, durable, execute):
        state = Mock()
        state.claim.return_value = {"action_kind": "link", "payload": {"project_id": 7, "operation": "link"}}
        durable.return_value = (Mock(status="PENDING"), True)
        execute.side_effect = RuntimeError("internal database details")

        with patch("src.ai_assistant.write.executor.validate_project_context"):
            result = execute_confirmed("id", state=state)

        self.assertFalse(result["success"])
        self.assertEqual(result["status"], "FAILED")
        self.assertNotIn("internal", result["message"])
        state.finish.assert_called_once_with("id", "FAILED")

    @patch("src.ai_assistant.write.executor._verify_link")
    @patch("src.ai_assistant.write.executor.validate_project_context")
    @patch("src.ai_assistant.write.executor.LinkObjectService.execute")
    @patch("src.ai_assistant.write.executor.WriteExecution.objects.get_or_create")
    def test_completion_persistence_failure_is_reconciliation_required(self, durable, execute, validate, verify):
        state = Mock()
        state.claim.return_value = {"action_kind": "link", "payload": {"project_id": 7, "operation": "link"}}
        execution = Mock(status="PENDING")
        execution.save.side_effect = [None, RuntimeError("database unavailable")]
        durable.return_value = (execution, True)
        execute.return_value = {"status": "success"}
        verify.return_value = {"verified": True}
        state.finish.return_value = None

        result = execute_confirmed("id", state=state)

        self.assertFalse(result["success"])
        self.assertEqual(result["status"], "RECONCILIATION_REQUIRED")

    @patch(
        "src.ai_assistant.write.executor.WriteExecution.objects.get_or_create",
        side_effect=RuntimeError("database unavailable"),
    )
    @patch("src.ai_assistant.write.executor.LinkObjectService.execute")
    def test_claimed_redis_state_does_not_execute_when_durable_claim_fails(self, execute, durable):
        state = Mock()
        state.claim.return_value = {"action_kind": "link", "payload": {"project_id": 7}}

        result = execute_confirmed("id", state=state)

        self.assertFalse(result["success"])
        self.assertEqual(result["status"], "UNAVAILABLE")
        execute.assert_not_called()

    @patch("src.ai_assistant.write.executor.WriteExecution.objects.get_or_create")
    def test_reconciliation_required_execution_cannot_be_retried(self, durable):
        execution = Mock(status="RECONCILIATION_REQUIRED")
        durable.return_value = (execution, False)
        state = Mock()
        state.claim.return_value = {"action_kind": "link", "payload": {"project_id": 7}}

        result = execute_confirmed("id", state=state)

        self.assertEqual(result["status"], "RECONCILIATION_REQUIRED")
        state.claim.assert_called_once_with("id")

    @patch("src.ai_assistant.write.executor.WriteExecution.objects.get")
    def test_missing_redis_returns_durable_completed_status(self, get_execution):
        get_execution.return_value = Mock(status="COMPLETED")
        state = Mock()
        state.claim.return_value = None

        result = execute_confirmed("id", state=state)

        self.assertEqual(result["status"], "COMPLETED")

    @patch("src.ai_assistant.write.executor.WriteExecution.objects.get")
    def test_missing_redis_does_not_execute_durable_claimed_state(self, get_execution):
        get_execution.return_value = Mock(status="CLAIMED")
        state = Mock()
        state.claim.return_value = None

        with patch("src.ai_assistant.write.executor.LinkObjectService.execute") as execute:
            result = execute_confirmed("id", state=state)

        self.assertEqual(result["status"], "RECONCILIATION_REQUIRED")
        execute.assert_not_called()

    @patch("src.ai_assistant.write.executor.WriteExecution.objects.get_or_create")
    def test_fresh_redis_claim_cannot_reexecute_durable_claimed_state(self, durable):
        durable.return_value = (Mock(status="CLAIMED"), False)
        state = Mock()
        state.claim.return_value = {"action_kind": "link", "payload": {"project_id": 7}}

        with patch("src.ai_assistant.write.executor.LinkObjectService.execute") as execute:
            result = execute_confirmed("id", state=state)

        self.assertEqual(result["status"], "RECONCILIATION_REQUIRED")
        execute.assert_not_called()
