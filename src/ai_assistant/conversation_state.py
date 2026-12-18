import json
from datetime import timedelta
from uuid import uuid4

import redis
from django.conf import settings

from src.ai_assistant.write.confirmation_state import ConfirmationStateError


CONVERSATION_TTL_SECONDS = 1800


class ConversationState:
    """Redis-backed conversation context isolated by an explicit conversation ID."""

    def __init__(self, redis_client=None, ttl_seconds=CONVERSATION_TTL_SECONDS):
        self.redis = redis_client or redis.from_url(settings.BROKER_URL, decode_responses=True)
        self.ttl_seconds = ttl_seconds
        self.key_prefix = "ai:conversation:"

    def _key(self, conversation_id):
        return f"{self.key_prefix}{conversation_id}"

    def _default(self):
        return {"pending_data": None, "pending_link": None, "history": []}

    def get_or_create(self, conversation_id=None):
        conversation_id = str(conversation_id or uuid4())
        try:
            raw = self.redis.get(self._key(conversation_id))
        except redis.RedisError as error:
            raise ConfirmationStateError("Conversation state is temporarily unavailable.") from error
        if not raw:
            return conversation_id, self._default()
        try:
            state = json.loads(raw)
        except (TypeError, ValueError) as error:
            raise ConfirmationStateError("Conversation state is invalid.") from error
        return conversation_id, state

    def save(self, conversation_id, state):
        state = {
            "pending_data": state.get("pending_data"),
            "pending_link": state.get("pending_link"),
            "history": state.get("history", [])[-6:],
        }
        try:
            self.redis.set(self._key(conversation_id), json.dumps(state), ex=self.ttl_seconds)
        except redis.RedisError as error:
            raise ConfirmationStateError("Conversation state is temporarily unavailable.") from error
        return state
