import logging
import hashlib
import time

from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings
from django.db import DatabaseError

from src.ai_assistant.models import AiProviderConfiguration


logger = logging.getLogger(__name__)
DEFAULT_MODEL = "claude-sonnet-4-5"
_MODEL_CACHE_TTL = 300
_model_cache = None


class AiCredentialError(RuntimeError):
    pass


def _fernet():
    key = getattr(settings, "AI_CREDENTIAL_ENCRYPTION_KEY", "")
    if not key:
        raise AiCredentialError("AI credential encryption is not configured.")
    try:
        return Fernet(key.encode() if isinstance(key, str) else key)
    except (ValueError, TypeError):
        raise AiCredentialError("AI credential encryption is not configured.") from None


def mask_key(value):
    return f"{value[:7]}••••{value[-4:]}" if len(value) >= 12 else "••••"


def get_configuration():
    try:
        return AiProviderConfiguration.objects.filter(id=1, provider="anthropic").first()
    except DatabaseError:
        logger.warning("AI provider configuration table is unavailable")
        return None


def get_configured_key_and_model():
    configuration = get_configuration()
    if configuration is None:
        return None, settings.CLAUDE_MODEL
    try:
        key = _fernet().decrypt(configuration.encrypted_api_key.encode()).decode()
    except (InvalidToken, UnicodeDecodeError):
        logger.exception("Unable to decrypt Anthropic credential")
        raise AiCredentialError("Configured AI credential is unavailable.") from None
    return key, configuration.model


def save_configuration(api_key, model):
    encrypted = _fernet().encrypt(api_key.encode()).decode()
    return AiProviderConfiguration.objects.update_or_create(
        id=1,
        defaults={
            "provider": "anthropic",
            "encrypted_api_key": encrypted,
            "model": model,
            "masked_key": mask_key(api_key),
        },
    )[0]


def remove_configuration():
    AiProviderConfiguration.objects.filter(id=1).delete()
    invalidate_model_cache()


def invalidate_model_cache():
    global _model_cache
    _model_cache = None


def list_models(api_key):
    global _model_cache
    cache_key = hashlib.sha256(api_key.encode()).hexdigest()
    now = time.monotonic()
    if _model_cache and _model_cache[0] == cache_key and now - _model_cache[1] < _MODEL_CACHE_TTL:
        return _model_cache[2]

    import anthropic

    client = anthropic.Anthropic(api_key=api_key, timeout=settings.AI_CLAUDE_TIMEOUT)
    values = []
    after_id = None
    while True:
        arguments = {"limit": 100}
        if after_id:
            arguments["after_id"] = after_id
        page = client.models.list(**arguments)
        values.extend(item.id for item in page.data)
        if not page.has_more or not page.data:
            break
        after_id = page.last_id
    _model_cache = (cache_key, now, sorted(set(values)))
    return _model_cache[2]


def validate_key(api_key):
    if not api_key.startswith("sk-ant-"):
        raise AiCredentialError("Anthropic API key validation failed.")
    import anthropic

    try:
        anthropic.Anthropic(api_key=api_key, timeout=settings.AI_CLAUDE_TIMEOUT).models.list(limit=1)
    except Exception as error:
        logger.warning("Anthropic credential validation failed")
        raise AiCredentialError("Anthropic API key validation failed.") from error
