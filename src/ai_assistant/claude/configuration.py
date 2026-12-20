import hashlib
import logging
import os
import tempfile
import time
from pathlib import Path

from django.conf import settings

logger = logging.getLogger(__name__)
_MODEL_CACHE_TTL = 300
_model_cache = None


class AiCredentialError(RuntimeError):
    pass


def mask_key(value):
    return f"{value[:7]}••••{value[-4:]}" if len(value) >= 12 else "••••"


def _env_path():
    return Path(settings.ROOT_DIR) / ".env"


_MANAGED_KEYS = ("ANTHROPIC_API_KEY", "CLAUDE_MODEL")
_env_cache = {"signature": None, "values": {}}


def _parse_env_value(raw):
    value = raw.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        value = value[1:-1]
    return value


def _file_values():
    """Managed settings currently present in .env, re-read only when the file changes.

    Each Gunicorn worker has its own os.environ, so a save handled by one worker never reaches the
    others. .env is shared, so every worker reads it (cached by inode, mtime and size) instead.
    """
    try:
        stat = _env_path().stat()
        signature = (stat.st_ino, stat.st_mtime_ns, stat.st_size)
        if _env_cache["signature"] != signature:
            values = {}
            for line in _env_path().read_text(encoding="utf-8").splitlines():
                for name in _MANAGED_KEYS:
                    if line.startswith(f"{name}="):
                        values[name] = _parse_env_value(line[len(name) + 1 :])
            _env_cache.update(signature=signature, values=values)
        return _env_cache["values"]
    except (OSError, UnicodeDecodeError):
        return {}


def get_configured_key_and_model():
    """Current key and model: .env wins when it defines them (an empty value means removed)."""
    values = _file_values()
    api_key, model = (values[name] if name in values else os.getenv(name, "") for name in _MANAGED_KEYS)
    return api_key.strip(), model.strip()


def _read_env_lines():
    try:
        lines = _env_path().read_text(encoding="utf-8").splitlines(keepends=True)
    except FileNotFoundError:
        return []
    if lines and not lines[-1].endswith("\n"):
        lines[-1] += "\n"  # so appended entries never merge into the last existing line
    return lines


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
    # Blank the values instead of deleting the lines: other workers still hold the startup value in
    # os.environ, and an explicit empty entry in the shared .env tells them the configuration was removed.
    lines = [line for line in _read_env_lines() if not line.startswith(("ANTHROPIC_API_KEY=", "CLAUDE_MODEL="))]
    lines += ["ANTHROPIC_API_KEY=\n", "CLAUDE_MODEL=\n"]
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
