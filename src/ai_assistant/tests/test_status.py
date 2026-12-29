from django.test import override_settings
from django.urls import resolve, reverse
from rest_framework import status
from rest_framework.test import APITestCase

from src.users.tests.factories import UserFactory


class AiAssistantStatusTests(APITestCase):
    def setUp(self):
        self.user = UserFactory()
        self.client.force_authenticate(user=self.user)
        self.url = reverse("ai_assistant:status")

    def test_status_endpoint_is_registered_and_returns_disabled_defaults(self):
        self.assertEqual(resolve("/api/v1/ai/status/").url_name, "status")

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(
            response.data,
            {
                "success": True,
                "app": "ai_assistant",
                "enabled": False,
                "data_agent_enabled": False,
                "code_agent_enabled": False,
            },
        )

    @override_settings(
        AI_ENABLED=True,
        AI_DATA_AGENT_ENABLED=True,
        AI_CODE_AGENT_ENABLED=True,
    )
    def test_status_reflects_enabled_flags(self):
        response = self.client.get(self.url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["enabled"], True)
        self.assertEqual(response.data["data_agent_enabled"], True)
        self.assertEqual(response.data["code_agent_enabled"], True)

    def test_status_requires_authentication(self):
        self.client.force_authenticate(user=None)

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)
