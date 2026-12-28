import logging
from threading import Lock

import anthropic
from django.conf import settings

from src.ai_assistant.activity import record_activity

from .configuration import AiCredentialError, get_configured_key_and_model
from .token_tracking import get_usage, record_usage

logger = logging.getLogger(__name__)


class ClaudeClient:
    """Lazy, injectable wrapper around the Anthropic messages API."""

    def __init__(self, client=None, api_key=None, model=None, timeout=None):
        self._client = client
        self._managed_client = client is None
        self._client_lock = Lock()
        self._api_key = api_key
        self.model = model if model is not None else (settings.CLAUDE_MODEL if client is not None else None)
        self.timeout = settings.AI_CLAUDE_TIMEOUT if timeout is None else timeout

    def _get_client(self):
        if not self._managed_client:
            return self._client
        with self._client_lock:
            self._resolve_configuration()
            if self._client is None or self._api_key != self._resolved_api_key:
                self._api_key = self._resolved_api_key
                self.model = self._resolved_model
                self._client = anthropic.Anthropic(
                    api_key=self._api_key,
                    timeout=self.timeout,
                )
            return self._client

    def _resolve_configuration(self):
        try:
            api_key, model = get_configured_key_and_model()
        except AiCredentialError as error:
            raise RuntimeError("Configured AI credential is unavailable.") from error
        if not api_key:
            raise RuntimeError("ANTHROPIC_API_KEY is not configured.")
        if not model:
            raise RuntimeError("CLAUDE_MODEL is not configured.")
        self._resolved_api_key = api_key
        self._resolved_model = model

    @staticmethod
    def _cached_system(system_prompt):
        if isinstance(system_prompt, list):
            return system_prompt
        return [{"type": "text", "text": system_prompt, "cache_control": {"type": "ephemeral"}}]

    @staticmethod
    def _cached_tools(tools):
        if not tools:
            return tools
        cached = [dict(tool) for tool in tools]
        cached[-1] = {**cached[-1], "cache_control": {"type": "ephemeral"}}
        return cached

    def send_message(self, *, messages, system_prompt, max_tokens=None, purpose="CHAT", tools=None):
        if not messages:
            raise ValueError("messages must not be empty")
        if not system_prompt:
            raise ValueError("system_prompt must not be empty")

        try:
            if self._managed_client:
                with self._client_lock:
                    self._resolve_configuration()
                    request_model = self._resolved_model
            else:
                request_model = self.model
            request = {
                "model": request_model,
                "max_tokens": max_tokens or settings.AI_MAX_TOKENS,
                "system": self._cached_system(system_prompt),
                "messages": messages,
            }
            if tools:
                request["tools"] = self._cached_tools(tools)
            logger.info(
                "Claude request started | purpose=%s | model=%s | tool_count=%s",
                purpose,
                request_model,
                len(tools or []),
            )
            record_activity(stage="claude", message=f"Claude {purpose.lower()} request started", status="running")
            response = self._get_client().messages.create(**request)
        except anthropic.APIError as error:
            record_activity(stage="claude", message=f"Claude {purpose.lower()} request failed", status="failed")
            logger.error(
                "Claude request failed | purpose=%s | error_type=%s",
                purpose,
                type(error).__name__,
            )
            raise

        record_usage(response)
        record_activity(stage="claude", message=f"Claude {purpose.lower()} request completed", status="completed")
        logger.info("Claude request completed | purpose=%s | usage=%s", purpose, get_usage())
        return response
