from types import SimpleNamespace
from unittest.mock import Mock

from django.test import SimpleTestCase, override_settings

from src.ai_assistant.agents.chat_agent import ChatAgent
from src.ai_assistant.claude.token_tracking import reset_usage, start_usage_tracking


class ChatAgentTests(SimpleTestCase):
    def tearDown(self):
        reset_usage()

    def test_greeting_is_deterministic_and_does_not_call_claude(self):
        client = Mock()

        result = ChatAgent(client).respond("Hello!")

        self.assertEqual(result["text"], "Hi! How can I help you with APT today?")
        client.send_message.assert_not_called()

    def test_thanks_is_deterministic_and_does_not_call_claude(self):
        client = Mock()

        result = ChatAgent(client).respond("thanks")

        self.assertEqual(result["text"], "You're welcome! How can I help with APT?")
        client.send_message.assert_not_called()

    @override_settings(AI_ENABLED=True, AI_MAX_TOKENS=2048)
    def test_conversational_request_uses_existing_claude_client(self):
        client = Mock()
        client.send_message.return_value = SimpleNamespace(
            content=[SimpleNamespace(type="text", text="APT is a tracking utility.")]
        )
        start_usage_tracking()

        result = ChatAgent(client).respond("What is APT?")

        self.assertEqual(result["text"], "APT is a tracking utility.")
        client.send_message.assert_called_once()
        call = client.send_message.call_args.kwargs
        self.assertEqual(call["purpose"], "CHAT")
        self.assertEqual(call["max_tokens"], 2048)

    @override_settings(AI_ENABLED=False)
    def test_non_deterministic_request_is_blocked_when_ai_is_disabled(self):
        client = Mock()

        with self.assertRaisesRegex(RuntimeError, "disabled"):
            ChatAgent(client).respond("What is APT?")

        client.send_message.assert_not_called()

    @override_settings(AI_ENABLED=True)
    def test_empty_claude_response_is_rejected(self):
        client = Mock()
        client.send_message.return_value = SimpleNamespace(content=[])

        with self.assertRaisesRegex(RuntimeError, "empty CHAT response"):
            ChatAgent(client).respond("Explain APT.")

    def test_empty_message_is_rejected_before_claude(self):
        client = Mock()

        with self.assertRaises(ValueError):
            ChatAgent(client).respond("  ")

        client.send_message.assert_not_called()
