import pytest
from django.contrib.auth.hashers import check_password
from django.urls import reverse
from faker import Faker
from rest_framework import status

from src.users.models import User
from src.users.tests.factories import UserFactory

fake = Faker()


@pytest.mark.django_db
class TestUserViews:
    def test_create_user_with_empty_data_returns_400(self, api_client):
        url = reverse("v1:user-list")
        response = api_client.post(url, {})
        assert response.status_code == status.HTTP_400_BAD_REQUEST

    def test_create_user_with_valid_data_returns_201_and_hashes_password(self, api_client):
        url = reverse("v1:user-list")
        payload = {"username": "test", "password": "test"}
        response = api_client.post(url, payload)
        assert response.status_code == status.HTTP_201_CREATED

        user = User.objects.get(pk=response.data.get("id"))
        assert user.username == "test"
        assert check_password("test", user.password)

    def test_get_user_detail_succeeds_for_authenticated_owner(self, api_client):
        user = UserFactory()
        access_token = user.get_tokens()["access"]
        api_client.credentials(HTTP_AUTHORIZATION=f"Bearer {access_token}")

        url = reverse("v1:user-detail", kwargs={"pk": user.pk})
        response = api_client.get(url)
        assert response.status_code == status.HTTP_200_OK

    def test_put_user_detail_updates_first_name_for_owner(self, api_client):
        user = UserFactory()
        access_token = user.get_tokens()["access"]
        api_client.credentials(HTTP_AUTHORIZATION=f"Bearer {access_token}")

        url = reverse("v1:user-detail", kwargs={"pk": user.pk})
        new_first_name = fake.first_name()
        response = api_client.put(url, {"first_name": new_first_name})
        assert response.status_code == status.HTTP_200_OK

        user.refresh_from_db()
        assert user.first_name == new_first_name

    def test_me_endpoint_returns_authenticated_user(self, auth_client):
        url = reverse("v1:user-me")
        response = auth_client.get(url)
        assert response.status_code == status.HTTP_200_OK
        assert response.data["username"] == auth_client.user.username
