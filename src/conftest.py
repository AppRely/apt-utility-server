"""Shared pytest fixtures across all Django apps."""

import pytest
from django.test import override_settings
from rest_framework.test import APIClient


@pytest.fixture
def tmp_media_root(tmp_path):
    """Isolate Django MEDIA_ROOT to a per-test temporary directory."""
    media_dir = tmp_path / "media"
    media_dir.mkdir(parents=True, exist_ok=True)
    with override_settings(MEDIA_ROOT=str(media_dir)):
        yield media_dir


@pytest.fixture
def api_client():
    """Return an unauthenticated DRF APIClient."""
    return APIClient()


@pytest.fixture
def auth_client():
    """Return a DRF APIClient authenticated as a freshly created User."""
    from src.users.tests.factories import UserFactory

    user = UserFactory()
    client = APIClient()
    client.force_authenticate(user=user)
    client.user = user
    return client
