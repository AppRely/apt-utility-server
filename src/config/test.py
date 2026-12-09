"""Isolated Django test settings for local and CI pytest execution."""

import os

from src.config.common import *  # noqa: F401, F403

TESTING = True
DEBUG = False

SECRET_KEY = os.getenv("DJANGO_SECRET_KEY", "test-secret-key-not-for-production")

EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
EMAIL_FROM = os.getenv("EMAIL_FROM", "noreply@example.com")

SENTRY_DSN = ""

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": os.getenv("DB_NAME", "apt_dev"),
        "USER": os.getenv("DB_USER", "postgres"),
        "PASSWORD": os.getenv("DB_PASSWORD", "postgres"),
        "HOST": os.getenv("DB_HOST", "db"),
        "PORT": os.getenv("DB_PORT", "5432"),
    }
}

INSTALLED_APPS += ("pytest_django",)  # noqa: F405
TEST_RUNNER = "pytest_django.runner.DjangoPytestRunner"
