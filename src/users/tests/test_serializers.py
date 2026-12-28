import pytest
from django.contrib.auth.hashers import check_password

from src.users.serializers import CreateUserSerializer


@pytest.mark.django_db
class TestCreateUserSerializer:
    def test_rejects_empty_data(self):
        serializer = CreateUserSerializer(data={})
        assert serializer.is_valid() is False

    def test_accepts_valid_data(self):
        serializer = CreateUserSerializer(data={"username": "test", "password": "test"})
        assert serializer.is_valid()

    def test_hashes_password_on_save(self):
        serializer = CreateUserSerializer(data={"username": "test", "password": "test"})
        assert serializer.is_valid()

        user = serializer.save()
        assert check_password("test", user.password)
