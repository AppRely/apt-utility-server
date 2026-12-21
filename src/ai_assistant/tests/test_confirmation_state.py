import json
from unittest.mock import Mock, patch

from django.test import SimpleTestCase

from src.ai_assistant.write.confirmation_state import (
    CONFIRMATION_TTL_SECONDS,
    ConfirmationState,
    ConfirmationStateError,
)

PREVIEW = {
    "action_kind": "link",
    "project_id": 7,
    "object_1_id": 1,
    "object_2_id": 2,
    "mutates_data": True,
}


class ConfirmationStateTests(SimpleTestCase):
    @patch("src.ai_assistant.write.confirmation_state.WriteExecution.objects.create")
    def test_create_stores_validated_preview_with_five_minute_ttl(self, create):
        client = Mock()
        client.set.return_value = True
        state = ConfirmationState(redis_client=client)

        action = state.create(PREVIEW)

        self.assertEqual(action["action_kind"], "link")
        self.assertEqual(action["payload"], PREVIEW)
        self.assertEqual(action["status"], "PENDING")
        client.set.assert_called_once()
        self.assertEqual(client.set.call_args.kwargs["ex"], CONFIRMATION_TTL_SECONDS)
        self.assertTrue(client.set.call_args.kwargs["nx"])

    @patch("src.ai_assistant.write.confirmation_state.WriteExecution.objects.create")
    def test_interpolation_operation_is_supported(self, create):
        client = Mock(set=Mock(return_value=True))
        state = ConfirmationState(redis_client=client)

        action = state.create({"action_kind": "interpolation", "mutates_data": True, "project_id": 7})

        self.assertEqual(action["action_kind"], "interpolation")

    def test_pending_retrieval_rejects_non_pending_state(self):
        client = Mock()
        client.get.return_value = json.dumps({"status": "CLAIMED"})

        self.assertIsNone(ConfirmationState(redis_client=client).get_pending("id"))

    def test_atomic_claim_uses_redis_eval_and_returns_claimed_action(self):
        client = Mock()
        client.eval.return_value = json.dumps({"status": "CLAIMED", "action_kind": "link"})
        state = ConfirmationState(redis_client=client)

        result = state.claim("id")

        self.assertEqual(result["status"], "CLAIMED")
        client.eval.assert_called_once()
        self.assertEqual(client.eval.call_args.args[1], 1)
        self.assertEqual(client.eval.call_args.args[3], 86400)

    def test_second_claim_or_expired_claim_returns_none(self):
        client = Mock()
        client.eval.return_value = False

        self.assertIsNone(ConfirmationState(redis_client=client).claim("id"))

    def test_cancel_uses_atomic_redis_script(self):
        client = Mock()
        client.eval.return_value = json.dumps({"status": "CANCELLED"})

        result = ConfirmationState(redis_client=client).cancel("id")

        self.assertEqual(result["status"], "CANCELLED")
        client.eval.assert_called_once()

    def test_execution_retention_can_be_configured_separately(self):
        client = Mock()
        client.eval.return_value = json.dumps({"status": "CLAIMED"})
        ConfirmationState(redis_client=client, execution_ttl_seconds=60).claim("id")
        self.assertEqual(client.eval.call_args.args[3], 60)

    def test_unknown_confirmation_returns_none(self):
        client = Mock()
        client.get.return_value = None
        self.assertIsNone(ConfirmationState(redis_client=client).get_pending("unknown"))

    @patch("src.ai_assistant.write.confirmation_state.redis.from_url")
    def test_redis_failure_is_safely_wrapped(self, from_url):
        client = Mock()
        client.set.side_effect = __import__("redis").RedisError("connection failed")
        state = ConfirmationState(redis_client=client)

        with self.assertRaises(ConfirmationStateError):
            state.create(PREVIEW)

    def test_invalid_preview_is_rejected_before_redis(self):
        client = Mock()
        with self.assertRaises(ValueError):
            ConfirmationState(redis_client=client).create({"action_kind": "link", "mutates_data": False})
        client.set.assert_not_called()

    @patch("src.ai_assistant.write.confirmation_state.WriteExecution.objects.create")
    def test_redis_creation_failure_marks_durable_execution_failed(self, create):
        client = Mock()
        client.set.side_effect = __import__("redis").RedisError("connection failed")
        state = ConfirmationState(redis_client=client)

        with self.assertRaises(ConfirmationStateError):
            state.create(PREVIEW)

        create.assert_called_once()
