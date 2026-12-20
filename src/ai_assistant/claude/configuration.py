import hashlib
import logging
import os
import tempfile
import time
from pathlib import Path

from django.conf import settings

logger = logging.getLogger(__name__)
DEFAULT_MODEL = "claude-sonnet-4-5"
_MODEL_CACHE_TTL = 300
_model_cache = None


class AiCredentialError(RuntimeError):
    pass


def mask_key(value):
    return f"{value[:7]}••••{value[-4:]}" if len(value) >= 12 else "••••"


def get_configured_key_and_model():
    return os.getenv("ANTHROPIC_API_KEY", "").strip(), os.getenv("CLAUDE_MODEL", "").strip()


def _env_path():
    return Path(settings.ROOT_DIR) / ".env"


def _read_env_lines():
    try:
        return _env_path().read_text(encoding="utf-8").splitlines(keepends=True)
    except FileNotFoundError:
        return []


def _target_owner(path, existing_stat):
    """Owner for the rewritten .env: the current owner, except never carry root forward.

    If the existing file is root-owned but the project directory is not (a bind-mounted
    host checkout), use the directory's owner so a stray root-owned .env is self-healed.
    """
    if existing_stat is None:
        return None
    if existing_stat.st_uid == 0:
        parent = path.parent.stat()
        if parent.st_uid != 0:
            return parent.st_uid, parent.st_gid
    return existing_stat.st_uid, existing_stat.st_gid


def _write_env_values(values):
    path = _env_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    existing_stat = path.stat() if path.exists() else None
    descriptor, temporary = tempfile.mkstemp(dir=path.parent, prefix=".env.")
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            stream.writelines(values)
        os.chmod(temporary, 0o600)
        owner = _target_owner(path, existing_stat)
        if owner:
            temporary_stat = os.stat(temporary)
            if (temporary_stat.st_uid, temporary_stat.st_gid) != owner:
                try:
                    os.chown(temporary, *owner)
                except OSError as error:
                    raise AiCredentialError("Unable to preserve .env ownership safely.") from error
            temporary_stat = os.stat(temporary)
            if (temporary_stat.st_uid, temporary_stat.st_gid) != owner:
                raise AiCredentialError("Unable to preserve .env ownership safely.")
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def save_configuration(api_key, model):
    lines = []
    replaced_key = False
    replaced_model = False
    for line in _read_env_lines():
        if line.startswith("ANTHROPIC_API_KEY="):
            lines.append(f"ANTHROPIC_API_KEY={api_key}\n")
            replaced_key = True
        elif line.startswith("CLAUDE_MODEL="):
            lines.append(f"CLAUDE_MODEL={model}\n")
            replaced_model = True
        else:
            lines.append(line)
    if not replaced_key:
        lines.append(f"ANTHROPIC_API_KEY={api_key}\n")
    if not replaced_model:
        lines.append(f"CLAUDE_MODEL={model}\n")
    _write_env_values(lines)
    os.environ["ANTHROPIC_API_KEY"] = api_key
    os.environ["CLAUDE_MODEL"] = model
    invalidate_model_cache()
    return mask_key(api_key)


def update_model_configuration(model):
    lines = []
    replaced_model = False
    for line in _read_env_lines():
        if line.startswith("CLAUDE_MODEL="):
            lines.append(f"CLAUDE_MODEL={model}\n")
            replaced_model = True
        else:
            lines.append(line)
    if not replaced_model:
        lines.append(f"CLAUDE_MODEL={model}\n")
    _write_env_values(lines)
    os.environ["CLAUDE_MODEL"] = model
    invalidate_model_cache()


def remove_configuration():
    lines = [line for line in _read_env_lines() if not line.startswith(("ANTHROPIC_API_KEY=", "CLAUDE_MODEL="))]
    _write_env_values(lines)
    os.environ.pop("ANTHROPIC_API_KEY", None)
    os.environ.pop("CLAUDE_MODEL", None)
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
