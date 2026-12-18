import re

from django.conf import settings

from src.ai_assistant.claude.client import ClaudeClient
from src.ai_assistant.claude.token_tracking import get_usage


class ChatAgent:
    """Process conversational requests without routing or tool execution."""

    _SIMPLE_RESPONSES = (
        (
            re.compile(r"^(?:hi|hello|hey|good morning|good afternoon|good evening)[!,.?\s]*$", re.IGNORECASE),
            "Hi! How can I help you with APT today?",
        ),
        (
            re.compile(r"^(?:thanks|thank you|thankyou|thx)[!,.?\s]*$", re.IGNORECASE),
            "You're welcome! How can I help with APT?",
        ),
    )

    def __init__(self, claude_client=None):
        self.claude_client = claude_client or ClaudeClient()

    @classmethod
    def _simple_response(cls, message):
        for pattern, response in cls._SIMPLE_RESPONSES:
            if pattern.fullmatch(message.strip()):
                return response
        return None

    @staticmethod
    def _text_from_response(response):
        content = getattr(response, "content", None) or []
        text = "\n".join(
            block.text for block in content if getattr(block, "type", None) == "text" and getattr(block, "text", None)
        ).strip()
        if not text:
            raise RuntimeError("Claude returned an empty CHAT response.")
        return text

    def respond(self, message, *, project_id=None, conversation_history=None):
        if not isinstance(message, str) or not message.strip():
            raise ValueError("message must not be empty")

        simple_response = self._simple_response(message)
        if simple_response is not None:
            return {"text": simple_response, "usage": get_usage()}

        if not settings.AI_ENABLED:
            raise RuntimeError("AI Assistant is disabled.")

        messages = list(conversation_history or [])
        messages.append({"role": "user", "content": message.strip()})
        response = self.claude_client.send_message(
            messages=messages,
            system_prompt=(
                "You are the APT AI Assistant. Answer conversational and conceptual "
                "questions clearly and briefly. Do not inspect files, retrieve project "
                "data, or perform actions."
            ),
            max_tokens=settings.AI_MAX_TOKENS,
            purpose="CHAT",
        )
        return {"text": self._text_from_response(response), "usage": get_usage()}
