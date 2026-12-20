import json
import logging

import anthropic
from django.conf import settings

from src.ai_assistant.activity import record_activity
from src.ai_assistant.claude.client import ClaudeClient
from src.ai_assistant.claude.token_tracking import get_usage
from src.ai_assistant.instructions import load_instruction
from src.ai_assistant.tools.data_registry import DATA_TOOLS, MAX_DATA_TOOL_CALLS, execute_data_tool
from src.ai_assistant.write.candidate_selection import CandidateSelectionState
from src.ai_assistant.write.confirmation_state import ConfirmationState
from src.ai_assistant.write.previews import _active_bounds, prepare_interpolation_preview, prepare_link_preview
from src.ai_assistant.write.response_formats import format_interpolation_preview

logger = logging.getLogger(__name__)
DATA_AGENT_INSTRUCTIONS = load_instruction("data_agent.md")


class DataAgent:
    """Run bounded, read-only Claude tool calls against Django DATA adapters."""

    def __init__(self, claude_client=None, tool_executor=execute_data_tool):
        self.claude_client = claude_client or ClaudeClient()
        self.tool_executor = tool_executor

    @staticmethod
    def _text(response):
        content = getattr(response, "content", None) or []
        return "\n".join(
            block.text for block in content if getattr(block, "type", None) == "text" and getattr(block, "text", None)
        ).strip()

    @staticmethod
    def _tool_blocks(response):
        return [
            block for block in (getattr(response, "content", None) or []) if getattr(block, "type", None) == "tool_use"
        ]

    def respond(self, message, *, project_id=None, conversation_history=None, pending_context=None):
        if not isinstance(message, str) or not message.strip():
            raise ValueError("message must not be empty")

        context = message.strip()
        if pending_context:
            logger.info("Pending DATA context merged | has_context=true")
            context = f"Pending conversation context: {json.dumps(pending_context, default=str)}\n\n{context}"
        if project_id is not None:
            context = f"Supplied project context: project_id={project_id}\n\nUser request:\n{context}"
        messages = list(conversation_history or [])
        messages.append({"role": "user", "content": context})
        tool_calls = 0
        executed_tools = []

        for _iteration in range(MAX_DATA_TOOL_CALLS + 1):
            response = self.claude_client.send_message(
                messages=messages,
                system_prompt=DATA_AGENT_INSTRUCTIONS,
                max_tokens=settings.AI_MAX_TOKENS,
                purpose="DATA",
                tools=DATA_TOOLS,
            )
            tool_blocks = self._tool_blocks(response)
            if not tool_blocks:
                text = self._text(response)
                if not text:
                    raise RuntimeError("Claude returned an empty DATA response.")
                return {
                    "agent": "DATA",
                    "text": text,
                    "tool_calls": executed_tools,
                    "usage": get_usage(),
                }

            messages.append({"role": "assistant", "content": response.content})
            tool_results = []
            for block in tool_blocks:
                record_activity(stage="data_tool", message=f"DATA tool {block.name} started", status="running")
                logger.info("DATA tool execution started | tool=%s", block.name)
                result = self.tool_executor(
                    block.name,
                    block.input,
                    call_count=tool_calls,
                )
                tool_calls += 1
                executed_tools.append({"name": block.name, "success": result.get("success", False)})
                logger.info(
                    "DATA tool execution completed | tool=%s | success=%s",
                    block.name,
                    result.get("success", False),
                )
                record_activity(
                    stage="data_tool",
                    message=f"DATA tool {block.name} {'completed' if result.get('success', False) else 'failed'}",
                    status="completed" if result.get("success", False) else "failed",
                )
                tool_results.append(
                    {
                        "type": "tool_result",
                        "tool_use_id": block.id,
                        "content": json.dumps(result, default=str),
                        "is_error": not result.get("success", False),
                    }
                )
                tool_data = result.get("data", result)
                if block.name == "find_trajectory_gaps" and result.get("success") and tool_data.get("gaps"):
                    preview = prepare_interpolation_preview(
                        project_id=tool_data.get("project_id", block.input.get("project_id")),
                        object_ids=[tool_data.get("object_id", block.input.get("object_id"))],
                    )
                    action = ConfirmationState().create(preview)
                    preview["scope"] = (
                        f"Object ID {tool_data.get('object_id', block.input.get('object_id'))} "
                        f"in Project {preview['project_id']}"
                    )
                    return {
                        "agent": "DATA",
                        "text": format_interpolation_preview(preview),
                        "tool_calls": executed_tools,
                        "action": action,
                        "usage": get_usage(),
                    }
                if block.name == "get_next_link_candidates" and result.get("success"):
                    candidates = tool_data.get("candidates", [])
                    if len(candidates) == 1:
                        candidate_id = candidates[0].get("object_id")
                        project_id = tool_data.get("project_id", block.input.get("project_id"))
                        source_id = tool_data.get("source_object_id", block.input.get("object_id"))
                        source_start, source_end = _active_bounds(project_id, source_id)
                        candidate_start, candidate_end = _active_bounds(project_id, candidate_id)
                        preview = prepare_link_preview(
                            project_id=project_id,
                            payload={
                                "operation": "link",
                                "object_1_id": source_id,
                                "object_1_start": source_start,
                                "object_1_end": source_end,
                                "object_2_id": candidate_id,
                                "object_2_start": candidate_start,
                                "object_2_end": candidate_end,
                            },
                        )
                        action = ConfirmationState().create(preview)
                        return {
                            "agent": "DATA",
                            "text": (
                                f"Object {candidate_id} is the only next-link candidate for "
                                f"Object {source_id} in Project {project_id}.\n\n"
                                f"- Candidate start frame: {candidates[0].get('start_frame')}\n"
                                f"- Coordinate distance: "
                                f"{candidates[0].get('coordinate_distance', candidates[0].get('distance'))}\n\n"
                                "Linking these trajectories will modify project data and "
                                "create an undoable backend operation. Do you want to continue?"
                            ),
                            "tool_calls": executed_tools,
                            "action": action,
                            "usage": get_usage(),
                        }
                    if len(candidates) > 1:
                        selection = CandidateSelectionState().create(
                            {
                                "project_id": tool_data.get("project_id"),
                                "source_object_id": tool_data.get("source_object_id"),
                                "source_end_frame": tool_data.get("source_end_frame"),
                                "candidates": candidates,
                            }
                        )
                        return {
                            "agent": "DATA",
                            "text": "Multiple next-link candidates found; selection required.",
                            "tool_calls": executed_tools,
                            "candidate_selection": selection,
                            "usage": get_usage(),
                        }
            messages.append({"role": "user", "content": tool_results})

        raise RuntimeError("DATA tool-call limit reached before Claude returned a final response.")

    def safe_respond(self, message, *, project_id=None, conversation_history=None, pending_context=None):
        try:
            return self.respond(
                message,
                project_id=project_id,
                conversation_history=conversation_history,
                pending_context=pending_context,
            )
        except anthropic.APIError:
            logger.exception("DATA Claude request failed")
            return {
                "agent": "DATA",
                "text": "The DATA request could not be completed.",
                "tool_calls": [],
                "usage": get_usage(),
            }
        except Exception:
            logger.exception("DATA Agent request failed")
            return {
                "agent": "DATA",
                "text": "The DATA request could not be completed safely.",
                "tool_calls": [],
                "usage": get_usage(),
            }
