import json
import logging
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import redis
from django.conf import settings

from src.ai_assistant.models import WriteExecution

logger = logging.getLogger(__name__)
CONFIRMATION_TTL_SECONDS = 300

_CLAIM_SCRIPT = """
local value = redis.call('GET', KEYS[1])
if not value then return false end
local action = cjson.decode(value)
if action['status'] ~= 'PENDING' then return false end
action['status'] = 'CLAIMED'
redis.call('SET', KEYS[1], cjson.encode(action), 'EX', ARGV[1])
return cjson.encode(action)
"""

_CANCEL_SCRIPT = """
local value = redis.call('GET', KEYS[1])
if not value then return false end
local action = cjson.decode(value)
if action['status'] ~= 'PENDING' then return false end
action['status'] = 'CANCELLED'
redis.call('SET', KEYS[1], cjson.encode(action), 'EX', ARGV[1])
return cjson.encode(action)
"""

_FINISH_SCRIPT = """
local value = redis.call('GET', KEYS[1])
if not value then return false end
local action = cjson.decode(value)
if action['status'] ~= 'CLAIMED' then return false end
action['status'] = ARGV[1]
redis.call('SET', KEYS[1], cjson.encode(action), 'EX', ARGV[2])
return cjson.encode(action)
"""


class ConfirmationStateError(RuntimeError):
    """Raised when confirmation state cannot be stored or accessed safely."""


class ConfirmationState:
    def __init__(self, redis_client=None, ttl_seconds=None, execution_ttl_seconds=None, key_prefix="ai:confirmation:"):
        self.redis = redis_client or redis.from_url(settings.BROKER_URL, decode_responses=True)
        self.ttl_seconds = settings.AI_CONFIRMATION_TTL if ttl_seconds is None else ttl_seconds
        self.execution_ttl_seconds = (
            settings.AI_EXECUTION_STATE_TTL if execution_ttl_seconds is None else execution_ttl_seconds
        )
        self.key_prefix = key_prefix

    def _key(self, confirmation_id):
        return f"{self.key_prefix}{confirmation_id}"

    def create(self, preview):
        if not isinstance(preview, dict) or preview.get("action_kind") not in {"link", "interpolation", "code_update"}:
            raise ValueError("A validated link, interpolation, or code_update preview is required.")
        if not preview.get("mutates_data"):
            raise ValueError("Only mutation previews can require confirmation.")

        now = datetime.now(timezone.utc)
        confirmation_id = str(uuid4())
        action = {
            "confirmation_id": confirmation_id,
            "action_kind": preview["action_kind"],
            "payload": preview,
            "created_at": now.isoformat(),
            "expires_at": (now + timedelta(seconds=self.ttl_seconds)).isoformat(),
            "status": "PENDING",
        }
        try:
            WriteExecution.objects.create(
                execution_id=confirmation_id,
                operation_type=preview["action_kind"],
                project_id=preview.get("project_id") or 0,
                payload=preview,
                status=WriteExecution.PENDING,
            )
            stored = self.redis.set(
                self._key(confirmation_id),
                json.dumps(action),
                ex=self.ttl_seconds,
                nx=True,
            )
        except redis.RedisError as error:
            logger.exception("Unable to create AI confirmation state")
            try:
                WriteExecution.objects.filter(execution_id=confirmation_id).update(
                    status=WriteExecution.FAILED,
                    completed_at=datetime.now(timezone.utc),
                )
            except Exception:
                logger.exception("Unable to mark failed AI write execution after Redis failure")
            raise ConfirmationStateError("Confirmation state is temporarily unavailable.") from error
        except Exception as error:
            logger.exception("Unable to create durable AI write execution state")
            raise ConfirmationStateError("Confirmation state is temporarily unavailable.") from error
        if not stored:
            try:
                WriteExecution.objects.filter(execution_id=confirmation_id).update(
                    status=WriteExecution.FAILED,
                    completed_at=datetime.now(timezone.utc),
                )
            except Exception:
                logger.exception("Unable to mark failed AI write execution after Redis rejection")
            raise ConfirmationStateError("Unable to create confirmation state.")
        return action

    def get_pending(self, confirmation_id):
        try:
            raw = self.redis.get(self._key(confirmation_id))
        except redis.RedisError as error:
            logger.exception("Unable to retrieve AI confirmation state")
            raise ConfirmationStateError("Confirmation state is temporarily unavailable.") from error
        if not raw:
            return None
        action = json.loads(raw)
        return action if action.get("status") == "PENDING" else None

    def claim(self, confirmation_id):
        try:
            raw = self.redis.eval(_CLAIM_SCRIPT, 1, self._key(confirmation_id), self.execution_ttl_seconds)
        except redis.RedisError as error:
            logger.exception("Unable to claim AI confirmation state")
            raise ConfirmationStateError("Confirmation state is temporarily unavailable.") from error
        return json.loads(raw) if raw else None

    def cancel(self, confirmation_id):
        try:
            raw = self.redis.eval(_CANCEL_SCRIPT, 1, self._key(confirmation_id), self.execution_ttl_seconds)
        except redis.RedisError as error:
            logger.exception("Unable to cancel AI confirmation state")
            raise ConfirmationStateError("Confirmation state is temporarily unavailable.") from error
        return json.loads(raw) if raw else None

    def finish(self, confirmation_id, status):
        if status not in {"COMPLETED", "FAILED"}:
            raise ValueError("Unsupported confirmation completion status.")
        try:
            raw = self.redis.eval(
                _FINISH_SCRIPT,
                1,
                self._key(confirmation_id),
                status,
                self.execution_ttl_seconds,
            )
        except redis.RedisError as error:
            logger.exception("Unable to finish AI confirmation state")
            raise ConfirmationStateError("Confirmation state is temporarily unavailable.") from error
        return json.loads(raw) if raw else None
