import json
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import redis
from django.conf import settings

from .confirmation_state import ConfirmationStateError


SELECTION_TTL_SECONDS = 300


class CandidateSelectionState:
    """Short-lived server-side state for selecting a calculated link candidate."""

    def __init__(self, redis_client=None, ttl_seconds=SELECTION_TTL_SECONDS):
        self.redis = redis_client or redis.from_url(settings.BROKER_URL, decode_responses=True)
        self.ttl_seconds = ttl_seconds
        self.key_prefix = "ai:candidate-selection:"

    def _key(self, selection_id):
        return f"{self.key_prefix}{selection_id}"

    def create(self, selection):
        selection_id = str(uuid4())
        now = datetime.now(timezone.utc)
        value = {
            **selection,
            "selection_id": selection_id,
            "created_at": now.isoformat(),
            "expires_at": (now + timedelta(seconds=self.ttl_seconds)).isoformat(),
        }
        try:
            stored = self.redis.set(self._key(selection_id), json.dumps(value), ex=self.ttl_seconds, nx=True)
        except redis.RedisError as error:
            raise ConfirmationStateError("Candidate selection is temporarily unavailable.") from error
        if not stored:
            raise ConfirmationStateError("Unable to create candidate selection.")
        return value

    def get(self, selection_id):
        try:
            raw = self.redis.get(self._key(selection_id))
        except redis.RedisError as error:
            raise ConfirmationStateError("Candidate selection is temporarily unavailable.") from error
        return json.loads(raw) if raw else None

    def delete(self, selection_id):
        try:
            return bool(self.redis.delete(self._key(selection_id)))
        except redis.RedisError as error:
            raise ConfirmationStateError("Candidate selection is temporarily unavailable.") from error
