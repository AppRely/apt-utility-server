import logging

import anthropic
from django.conf import settings

from .token_tracking import record_usage

logger = logging.getLogger(__name__)


class ClaudeClient:
    """Lazy, injectable wrapper around the Anthropic messages API."""

    def __init__(self, client=None, api_key=None, model=None, timeout=None):
        self._client = client
        self._api_key = settings.ANTHROPIC_API_KEY if api_key is None else api_key
        self.model = model or settings.CLAUDE_MODEL
        self.timeout = settings.AI_CLAUDE_TIMEOUT if timeout is None else timeout

    def _get_client(self):
        if self._client is None:
            if not self._api_key:
                raise RuntimeError("ANTHROPIC_API_KEY is not configured.")
            self._client = anthropic.Anthropic(
                api_key=self._api_key,
                timeout=self.timeout,
            )
        return self._client

    def send_message(self, *, messages, system_prompt, max_tokens=None, purpose="CHAT", tools=None):
        if not messages:
            raise ValueError("messages must not be empty")
        if not system_prompt:
            raise ValueError("system_prompt must not be empty")

        try:
            request = {
                "model": self.model,
                "max_tokens": max_tokens or settings.AI_MAX_TOKENS,
                "system": system_prompt,
                "messages": messages,
            }
            if tools:
                request["tools"] = tools
            response = self._get_client().messages.create(**request)
        except anthropic.APIError:
            logger.exception("Claude request failed | purpose=%s", purpose)
            raise

        record_usage(response)
        logger.info("Claude request completed | purpose=%s", purpose)
        return response
