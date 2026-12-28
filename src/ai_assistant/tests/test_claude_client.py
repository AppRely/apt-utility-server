from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.test import SimpleTestCase, override_settings

from src.ai_assistant.claude.client import ClaudeClient
from src.ai_assistant.claude.token_tracking import (
    get_usage,
    reset_usage,
    start_usage_tracking,
)


class ClaudeClientTests(SimpleTestCase):
    def tearDown(self):
        reset_usage()

    @override_settings(
        ANTHROPIC_API_KEY="test-key",
        CLAUDE_MODEL="test-model",
        AI_MAX_TOKENS=2048,
        AI_CLAUDE_TIMEOUT=12,
    )
    @patch("src.ai_assistant.claude.client.anthropic.Anthropic")
    def test_client_is_lazy_and_sends_configured_request(self, anthropic_class):
        response = SimpleNamespace(
            usage=SimpleNamespace(
                input_tokens=10,
                output_tokens=4,
                cache_creation_input_tokens=2,
                cache_read_input_tokens=1,
            )
        )
        mock_client = Mock()
        mock_client.messages.create.return_value = response
        anthropic_class.return_value = mock_client
        client = ClaudeClient()

        anthropic_class.assert_not_called()
        start_usage_tracking()
        result = client.send_message(
            messages=[{"role": "user", "content": "Hello"}],
            system_prompt="You are an APT assistant.",
        )

        self.assertIs(result, response)
        anthropic_class.assert_called_once_with(api_key="test-key", timeout=12)
        mock_client.messages.create.assert_called_once_with(
            model="test-model",
            max_tokens=2048,
            system="You are an APT assistant.",
            messages=[{"role": "user", "content": "Hello"}],
        )
        self.assertEqual(get_usage()["total_tokens"], 17)

    @override_settings(ANTHROPIC_API_KEY="")
    @patch("src.ai_assistant.claude.client.anthropic.Anthropic")
    def test_missing_key_fails_without_constructing_client(self, anthropic_class):
        with self.assertRaisesRegex(RuntimeError, "ANTHROPIC_API_KEY"):
            ClaudeClient().send_message(
                messages=[{"role": "user", "content": "Hello"}],
                system_prompt="You are an APT assistant.",
            )
        anthropic_class.assert_not_called()

    def test_dependency_injection_avoids_sdk_constructor(self):
        injected = Mock()
        injected.messages.create.return_value = SimpleNamespace(usage=None)

        with patch("src.ai_assistant.claude.client.anthropic.Anthropic") as anthropic_class:
            ClaudeClient(client=injected).send_message(
                messages=[{"role": "user", "content": "Hello"}],
                system_prompt="You are an APT assistant.",
            )

        anthropic_class.assert_not_called()
        injected.messages.create.assert_called_once()

    def test_empty_inputs_are_rejected_before_sdk_call(self):
        injected = Mock()
        client = ClaudeClient(client=injected)

        with self.assertRaises(ValueError):
            client.send_message(messages=[], system_prompt="prompt")
        with self.assertRaises(ValueError):
            client.send_message(messages=[{"role": "user", "content": "x"}], system_prompt="")
        injected.messages.create.assert_not_called()
