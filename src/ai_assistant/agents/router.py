import logging

from django.conf import settings

from src.ai_assistant.agents.chat_agent import ChatAgent
from src.ai_assistant.agents.data_agent import DataAgent
from src.ai_assistant.agents.code_agent import CodeAgent
from src.ai_assistant.claude.client import ClaudeClient
from src.ai_assistant.context.project_context import validate_project_context

logger = logging.getLogger(__name__)

VALID_CATEGORIES = {"CHAT", "DATA", "CODE", "BOTH", "CLARIFY"}

ROUTER_SYSTEM_PROMPT = """
You are the APT assistant request router.

Return exactly one category word: CHAT, DATA, CODE, BOTH, or CLARIFY.

CHAT is for greetings, explanations, conceptual questions, and general
questions that do not require actual project data or source-code inspection.
DATA is for actual project, object, trajectory, or frame data.
CODE is for inspecting, creating, modifying, or debugging source code.
BOTH is only for requests requiring both actual project data and code work.
CLARIFY is only for genuinely ambiguous requests.

Do not use CLARIFY merely because a recognizable DATA request is missing an
identifier. Do not add explanations or punctuation.
""".strip()


class RequestRouter:
    """Classify requests and dispatch only the enabled CHAT path."""

    def __init__(self, claude_client=None, chat_agent=None, data_agent=None, code_agent=None):
        self.claude_client = claude_client or ClaudeClient()
        self.chat_agent = chat_agent or ChatAgent(self.claude_client)
        self.data_agent = data_agent or DataAgent(self.claude_client)
        self.code_agent = code_agent or CodeAgent(self.claude_client)

    @staticmethod
    def _context(user_message, project_id=None, conversation_history=None, pending_context=None):
        prior = "\n".join(
            f"{item.get('role')}: {item.get('content')}" for item in (conversation_history or [])
        )
        pending = f"\nPending context: {pending_context}" if pending_context else ""
        if project_id is None:
            return f"Recent conversation:\n{prior}\n{pending}\n\nUser request:\n{user_message}" if prior or pending else user_message
        return f"Active APT project context: project_id={project_id}.\nRecent conversation:\n{prior}{pending}\n\nUser request:\n{user_message}"

    @staticmethod
    def _category(response):
        content = getattr(response, "content", None) or []
        text = " ".join(
            block.text for block in content if getattr(block, "type", None) == "text" and getattr(block, "text", None)
        ).strip()
        category = text.upper().split()[0] if text else "CLARIFY"
        if category not in VALID_CATEGORIES:
            logger.warning("Unexpected router response: %s", text)
            return "CLARIFY"
        return category

    def route(self, user_message, *, project_id=None, conversation_history=None, pending_context=None):
        if not isinstance(user_message, str) or not user_message.strip():
            raise ValueError("user_message must not be empty")

        if not settings.AI_ENABLED:
            return {
                "category": "DISABLED",
                "response": "AI Assistant is disabled.",
                "usage": None,
            }

        response = self.claude_client.send_message(
            messages=[
                {
                    "role": "user",
                    "content": self._context(user_message.strip(), project_id, conversation_history, pending_context),
                }
            ],
            system_prompt=ROUTER_SYSTEM_PROMPT,
            max_tokens=settings.AI_ROUTER_MAX_TOKENS,
            purpose="ROUTER",
        )
        category = self._category(response)
        logger.info("AI router classified request | category=%s", category)

        if category == "CHAT":
            chat_result = self.chat_agent.respond(user_message, project_id=project_id, conversation_history=conversation_history)
            return {
                "category": category,
                "response": chat_result["text"],
                "usage": chat_result.get("usage"),
            }
        if category == "DATA":
            if not settings.AI_DATA_AGENT_ENABLED:
                logger.info("DATA Agent disabled")
                return {
                    "category": category,
                    "response": "DATA Agent integration is disabled.",
                    "usage": None,
                    "tool_calls": [],
                }
            logger.info("DATA Agent selected and started")
            validated_project_id = project_id
            if project_id is not None:
                validated_project_id = validate_project_context(project_id).project.project_id
            result = self.data_agent.safe_respond(
                user_message,
                project_id=validated_project_id,
                conversation_history=conversation_history,
                pending_context=pending_context,
            )
            logger.info("DATA Agent completed | tool_calls=%s", len(result.get("tool_calls", [])))
            return {
                "category": category,
                "response": result["text"],
                "usage": result.get("usage"),
                "tool_calls": result.get("tool_calls", []),
                "candidate_selection": result.get("candidate_selection"),
                "action": result.get("action"),
            }
        if category == "CODE":
            if settings.AI_CODE_AGENT_ENABLED:
                logger.info("CODE Agent selected and started")
                result = self.code_agent.safe_respond(user_message)
                return {"category": category, "response": result["text"], "usage": result.get("usage"), "tool_calls": result.get("tool_calls", 0)}
            return {
                "category": category,
                "response": "CODE Agent integration is disabled.",
                "usage": None,
            }
        if category == "BOTH":
            return {
                "category": category,
                "response": "Combined DATA and CODE integration is not enabled yet.",
                "usage": None,
            }
        return {
            "category": "CLARIFY",
            "response": "Could you clarify what you would like help with?",
            "usage": None,
        }
