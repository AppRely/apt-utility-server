from unittest.mock import patch

from django.test import TestCase, override_settings
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APITestCase

from src.ai_assistant.claude.token_tracking import get_usage, start_usage_tracking
from src.users.tests.factories import UserFactory


class AiRequestTests(APITestCase):
    def setUp(self):
        self.user = UserFactory()
        self.client.force_authenticate(user=self.user)
        self.url = reverse("ai_assistant:request")

    @override_settings(AI_ENABLED=False)
    def test_disabled_ai_does_not_invoke_router(self):
        with patch("src.ai_assistant.views.RequestRouter") as router:
            response = self.client.post(self.url, {"message": "Hello"}, format="json")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertFalse(response.data["success"])
        self.assertIsNone(response.data["usage"])
        router.assert_not_called()

    @override_settings(AI_ENABLED=True)
    def test_request_returns_consistent_chat_response(self):
        with patch("src.ai_assistant.views.RequestRouter") as router:
            router.return_value.route.return_value = {
                "category": "CHAT",
                "response": "Hello from CHAT.",
                "usage": {"api_calls": 2, "total_tokens": 12},
            }
            response = self.client.post(
                self.url,
                {"message": "Hello", "project_id": 7},
                format="json",
            )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["agent"], "CHAT")
        self.assertEqual(response.data["response"], "Hello from CHAT.")
        router.return_value.route.assert_called_once_with("Hello", project_id=7)

    @override_settings(AI_ENABLED=True)
    def test_data_and_code_are_returned_without_tool_execution(self):
        for category in ("DATA", "CODE"):
            with self.subTest(category=category), patch("src.ai_assistant.views.RequestRouter") as router:
                router.return_value.route.return_value = {
                    "category": category,
                    "response": f"{category} deferred.",
                    "usage": {"api_calls": 1, "total_tokens": 5},
                }
                response = self.client.post(self.url, {"message": "request"}, format="json")
                self.assertEqual(response.data["agent"], category)
                self.assertEqual(response.data["response"], f"{category} deferred.")

    @override_settings(AI_ENABLED=True, AI_DATA_AGENT_ENABLED=False)
    def test_data_flag_disabled_returns_controlled_response(self):
        with patch("src.ai_assistant.views.RequestRouter") as router:
            router.return_value.route.return_value = {
                "category": "DATA",
                "response": "DATA Agent integration is disabled.",
                "usage": None,
            }
            response = self.client.post(self.url, {"message": "Count objects"}, format="json")

        self.assertEqual(response.data["agent"], "DATA")
        self.assertEqual(response.data["response"], "DATA Agent integration is disabled.")

    def test_request_requires_authentication(self):
        self.client.force_authenticate(user=None)
        response = self.client.post(self.url, {"message": "Hello"}, format="json")
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    @override_settings(AI_ENABLED=True)
    def test_invalid_message_is_rejected(self):
        response = self.client.post(self.url, {"message": ""}, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)


class TokenCleanupTests(TestCase):
    def test_usage_is_reset_after_exception(self):
        token = start_usage_tracking()
        try:
            raise RuntimeError("expected")
        except RuntimeError:
            usage = __import__("src.ai_assistant.claude.token_tracking", fromlist=["reset_usage"]).reset_usage(token)

        self.assertEqual(usage["api_calls"], 0)
        self.assertIsNone(get_usage())
