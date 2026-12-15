import pytest
from django.urls import reverse
from rest_framework import status

from src.users.tests.factories import UserFactory


@pytest.mark.django_db
class TestUserPermissions:
    def test_anonymous_request_to_user_detail_is_rejected(self, api_client):
        user = UserFactory()
        url = reverse("v1:user-detail", kwargs={"pk": user.pk})
        response = api_client.put(url, {"first_name": "Blocked"})
        assert response.status_code in (status.HTTP_401_UNAUTHORIZED, status.HTTP_403_FORBIDDEN)

    def test_non_owner_cannot_update_another_user_profile(self, auth_client):
        other_user = UserFactory()
        url = reverse("v1:user-detail", kwargs={"pk": other_user.pk})

        # Safe method (GET) allowed by IsUserOrReadOnly
        get_response = auth_client.get(url)
        assert get_response.status_code == status.HTTP_200_OK

        # Unsafe method (PUT) denied for non-owner
        put_response = auth_client.put(url, {"first_name": "Tampered"})
        assert put_response.status_code == status.HTTP_403_FORBIDDEN

    def test_anonymous_get_on_user_detail_allowed_by_is_user_or_read_only(self, api_client):
        user = UserFactory()
        url = reverse("v1:user-detail", kwargs={"pk": user.pk})
        response = api_client.get(url)
        assert response.status_code == status.HTTP_200_OK
