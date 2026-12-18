import json
import logging

import anthropic
from django.conf import settings

from src.ai_assistant.claude.client import ClaudeClient
from src.ai_assistant.claude.token_tracking import get_usage
from src.ai_assistant.tools.code_tools import CODE_TOOLS, execute_code_tool

logger = logging.getLogger(__name__)
CODE_AGENT_INSTRUCTIONS = """You are the APT CODE Agent. Inspect only the provided frontend/backend projects. Never access environment files, secrets, blocked directories, or paths outside the project roots. Use read-only tools to understand the task, then use create_file or update_file only for AI-generated feature files. Never execute shell commands, SQL, or arbitrary code. Keep tool calls bounded and report only completed work."""
MAX_TOOL_CALLS = 20


class CodeAgent:
    def __init__(self, claude_client=None, tool_executor=execute_code_tool):
        self.claude_client = claude_client or ClaudeClient()
        self.tool_executor = tool_executor

    @staticmethod
    def _text(response):
        return "\n".join(getattr(block, "text", "") for block in getattr(response, "content", []) if getattr(block, "type", None) == "text").strip()

    def respond(self, message):
        if not isinstance(message, str) or not message.strip(): raise ValueError("message must not be empty")
        messages = [{"role": "user", "content": message.strip()}]
        calls = 0
        logger.info("CODE Agent started")
        for _ in range(MAX_TOOL_CALLS + 1):
            response = self.claude_client.send_message(messages=messages, system_prompt=CODE_AGENT_INSTRUCTIONS, max_tokens=settings.AI_MAX_TOKENS, purpose="CODE", tools=CODE_TOOLS)
            blocks = [block for block in getattr(response, "content", []) if getattr(block, "type", None) == "tool_use"]
            if not blocks:
                text = self._text(response)
                if not text: raise RuntimeError("Claude returned an empty CODE response.")
                return {"agent": "CODE", "text": text, "tool_calls": calls, "usage": get_usage()}
            messages.append({"role": "assistant", "content": response.content})
            results = []
            for block in blocks:
                if calls >= MAX_TOOL_CALLS:
                    result = {"success": False, "error": "CODE tool-call limit reached."}
                else:
                    logger.info("CODE tool execution started | tool=%s", block.name)
                    try: result = {"success": True, "data": self.tool_executor(block.name, block.input)}
                    except Exception:
                        logger.exception("CODE tool execution failed | tool=%s", block.name)
                        result = {"success": False, "error": "CODE tool execution failed safely."}
                    logger.info("CODE tool execution completed | tool=%s | success=%s", block.name, result["success"])
                    calls += 1
                results.append({"type": "tool_result", "tool_use_id": block.id, "content": json.dumps(result), "is_error": not result["success"]})
            messages.append({"role": "user", "content": results})
        raise RuntimeError("CODE tool-call limit reached before a final response.")

    def safe_respond(self, message):
        try: return self.respond(message)
        except anthropic.APIError:
            logger.warning("CODE Claude request failed")
        except Exception:
            logger.exception("CODE Agent request failed")
        return {"agent": "CODE", "text": "The CODE request could not be completed safely.", "tool_calls": 0, "usage": get_usage()}
