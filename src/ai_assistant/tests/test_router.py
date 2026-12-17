from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.test import SimpleTestCase, override_settings

from src.ai_assistant.agents.router import RequestRouter


def claude_response(text):
    return SimpleNamespace(content=[SimpleNamespace(type="text", text=text)])


class RequestRouterTests(SimpleTestCase):
    @override_settings(AI_ENABLED=True, AI_ROUTER_MAX_TOKENS=120)
    def test_chat_is_dispatched_to_existing_chat_agent(self):
        claude = Mock()
        claude.send_message.return_value = claude_response("CHAT")
        chat = Mock()
        chat.respond.return_value = {"text": "Hello from CHAT.", "usage": {"total_tokens": 2}}

        result = RequestRouter(claude_client=claude, chat_agent=chat).route("What is APT?", project_id=7)

        self.assertEqual(result["category"], "CHAT")
        self.assertEqual(result["response"], "Hello from CHAT.")
        chat.respond.assert_called_once_with("What is APT?", project_id=7)
        call = claude.send_message.call_args.kwargs
        self.assertEqual(call["purpose"], "ROUTER")
        self.assertEqual(call["max_tokens"], 120)
        self.assertIn("project_id=7", call["messages"][0]["content"])

    @override_settings(AI_ENABLED=True)
    def test_data_is_deferred_without_executing_tools(self):
        claude = Mock()
        claude.send_message.return_value = claude_response("DATA")
        chat = Mock()

        result = RequestRouter(claude_client=claude, chat_agent=chat).route("Count objects")

        self.assertEqual(result["category"], "DATA")
        self.assertIn("not enabled", result["response"])
        chat.respond.assert_not_called()

    @override_settings(AI_ENABLED=True, AI_DATA_AGENT_ENABLED=True)
    @patch("src.ai_assistant.agents.router.validate_project_context")
    def test_enabled_data_is_dispatched_with_validated_project(self, validate):
        claude = Mock()
        claude.send_message.return_value = claude_response("DATA")
        data = Mock()
        data.safe_respond.return_value = {
            "text": "There are two objects.",
            "tool_calls": [{"name": "get_project_object_count", "success": True}],
            "usage": {"api_calls": 2, "total_tokens": 15},
        }
        validate.return_value.project.project_id = 7

        result = RequestRouter(claude_client=claude, data_agent=data).route("Count objects", project_id=7)

        self.assertEqual(result["category"], "DATA")
        self.assertEqual(result["response"], "There are two objects.")
        validate.assert_called_once_with(7)
        data.safe_respond.assert_called_once_with("Count objects", project_id=7)

    @override_settings(AI_ENABLED=True, AI_DATA_AGENT_ENABLED=True)
    def test_enabled_data_without_project_context_reaches_data_agent(self):
        claude = Mock()
        claude.send_message.return_value = claude_response("DATA")
        data = Mock()
        data.safe_respond.return_value = {"text": "Please provide a project ID.", "tool_calls": [], "usage": None}

        result = RequestRouter(claude_client=claude, data_agent=data).route("Find gaps")

        self.assertEqual(result["response"], "Please provide a project ID.")
        data.safe_respond.assert_called_once_with("Find gaps", project_id=None)

    @override_settings(AI_ENABLED=True)
    def test_code_is_deferred_without_executing_tools(self):
        claude = Mock()
        claude.send_message.return_value = claude_response("CODE")

        result = RequestRouter(claude_client=claude).route("Change the frontend")

        self.assertEqual(result["category"], "CODE")
        self.assertIn("disabled", result["response"])

    @override_settings(AI_ENABLED=True)
    def test_malformed_router_output_falls_back_to_clarify(self):
        claude = Mock()
        claude.send_message.return_value = claude_response("unexpected output")

        result = RequestRouter(claude_client=claude).route("Something unclear")

        self.assertEqual(result["category"], "CLARIFY")
        self.assertIn("clarify", result["response"])

    @override_settings(AI_ENABLED=False)
    def test_disabled_ai_does_not_call_claude(self):
        claude = Mock()

        result = RequestRouter(claude_client=claude).route("Hello")

        self.assertEqual(result["category"], "DISABLED")
        claude.send_message.assert_not_called()

    def test_empty_request_is_rejected(self):
        router = RequestRouter(claude_client=Mock())

        with self.assertRaises(ValueError):
            router.route(" ")
