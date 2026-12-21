from unittest.mock import patch

from django.urls import reverse
from rest_framework import status
from rest_framework.test import APISimpleTestCase


class ApiKeyConfigurationTests(APISimpleTestCase):
    def setUp(self):
        self.url = reverse("ai_assistant:api-key-configure")

    def test_change_model_without_api_key_succeeds(self):
        with (
            patch(
                "src.ai_assistant.views.get_configured_key_and_model",
                return_value=("test-configured-key", "claude-old"),
            ),
            patch("src.ai_assistant.views.list_models", return_value=["claude-old", "claude-fable-5"]),
            patch("src.ai_assistant.views.update_model_configuration") as update_model,
        ):
            response = self.client.post(self.url, {"model": "claude-fable-5"}, format="json")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["model"], "claude-fable-5")
        update_model.assert_called_once_with("claude-fable-5")

    def test_change_model_with_blank_api_key_succeeds(self):
        with (
            patch(
                "src.ai_assistant.views.get_configured_key_and_model",
                return_value=("test-configured-key", "claude-old"),
            ),
            patch("src.ai_assistant.views.list_models", return_value=["claude-old", "claude-fable-5"]),
            patch("src.ai_assistant.views.update_model_configuration") as update_model,
            patch("src.ai_assistant.views.validate_key") as validate_key,
        ):
            response = self.client.post(self.url, {"api_key": "", "model": "claude-fable-5"}, format="json")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["model"], "claude-fable-5")
        validate_key.assert_not_called()
        update_model.assert_called_once_with("claude-fable-5")

    def test_change_model_rejects_unavailable_model(self):
        with (
            patch(
                "src.ai_assistant.views.get_configured_key_and_model",
                return_value=("test-configured-key", "claude-old"),
            ),
            patch("src.ai_assistant.views.list_models", return_value=["claude-old"]),
        ):
            response = self.client.post(self.url, {"model": "claude-unknown"}, format="json")

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("not available", response.data["detail"])

    def test_empty_payload_is_rejected(self):
        response = self.client.post(self.url, {}, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
