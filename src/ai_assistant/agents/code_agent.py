import json
import logging
import re

import anthropic
from django.conf import settings

from src.ai_assistant.activity import record_activity
from src.ai_assistant.claude.client import ClaudeClient
from src.ai_assistant.claude.token_tracking import get_usage
from src.ai_assistant.instructions import load_instruction
from src.ai_assistant.tools.code_tools import CODE_TOOLS, CodeToolValidationError, _root, execute_code_tool

logger = logging.getLogger(__name__)
CODE_AGENT_INSTRUCTIONS = (
    load_instruction("code_agent.md")
    + "\n\nPROJECT MAP (read this before frontend exploration):\n"
    + load_instruction("project_map.md")
)
MAX_TOOL_CALLS = 8
MAX_READ_ONLY_TOOL_CALLS = 5
READ_ONLY_TOOLS = {"inspect_path", "list_files", "search_files", "search_content", "read_file", "read_file_range"}
WRITE_TOOLS = {"create_file", "update_file"}
# Cheap path checks; they still count toward MAX_TOOL_CALLS but not the exploration budget.
UNCOUNTED_READ_TOOLS = {"inspect_path", "list_files"}
SUMMARY_RESULT_CHARS = 400
SUMMARY_MAX_CHARS = 2500
TRUNCATED_RESPONSE_TEXT = (
    "The CODE response reached its output limit before the implementation was complete. "
    "No incomplete tool calls were executed and no files were written from it. "
    "Please make the request more specific or split it into smaller parts."
)


def classify_code_task(user_request):
    """Classify edit-oriented requests without an additional model call (POC behavior)."""
    if re.search(
        r"\b(modif(?:y|ying|ied)|update|fix|bug|existing|change|correct|repair)\b", user_request, re.IGNORECASE
    ):
        return "MODIFY"
    return "CREATE"


def _get_value(item, key, default=None):
    """Read a field from either a dictionary or an SDK object."""
    if isinstance(item, dict):
        return item.get(key, default)
    return getattr(item, key, default)


def clean_assistant_content(content):
    """Keep only text and tool_use blocks in conversation history (drops thinking etc.)."""
    return [block for block in content if _get_value(block, "type") in {"text", "tool_use"}]


def compact_conversation(messages, original_prompt, progress_summary, keep_recent_cycles=1):
    """Summarize older completed tool cycles; keep the original request and the latest cycle.

    A cycle is one assistant tool_use message followed by its user tool_result message.
    Whole cycles are either summarized or kept, so tool_use/tool_result pairs never split.
    """
    conversation = messages[1:]
    if len(conversation) % 2 != 0:
        return messages, progress_summary
    cycles = [(conversation[i], conversation[i + 1]) for i in range(0, len(conversation), 2)]
    if len(cycles) <= keep_recent_cycles:
        return messages, progress_summary
    old_cycles = cycles[:-keep_recent_cycles]
    recent_cycles = cycles[-keep_recent_cycles:]

    verified_helpers = []
    verified_responses = []
    inspected_paths = []
    created_paths = []
    remaining_tasks = []

    def clip(value, limit=SUMMARY_RESULT_CHARS):
        return str(value).replace("\n", " ").strip()[:limit]

    for assistant_message, user_message in old_cycles:
        tool_names = {}
        for block in assistant_message["content"]:
            if _get_value(block, "type") == "tool_use":
                tool_names[_get_value(block, "id")] = (_get_value(block, "name"), _get_value(block, "input", {}))
        for result in user_message["content"]:
            tool_info = tool_names.get(_get_value(result, "tool_use_id"))
            if not tool_info:
                continue
            tool_name, arguments = tool_info
            if _get_value(result, "is_error", False):
                remaining_tasks.append(f"{tool_name}: {clip(_get_value(result, 'content', 'tool failed'))}")
                continue
            path = arguments.get("relative_path") if isinstance(arguments, dict) else None
            if path:
                inspected_paths.append(str(path))
            output = _get_value(result, "content", "")
            if tool_name == "create_file" and isinstance(arguments, dict):
                created_paths.append(str(arguments.get("relative_path", "")))
            if tool_name == "read_file" and isinstance(path, str) and path.startswith("src/lib/api/"):
                exports = [
                    line.strip() for line in str(output).splitlines() if re.search(r"\bexport\b|\bfunction\b", line)
                ]
                if exports:
                    verified_helpers.append(f"{path}: {clip(' '.join(exports))}")
                response_lines = [
                    line.strip()
                    for line in str(output).splitlines()
                    if re.search(r"response|return|data|fields", line, re.IGNORECASE)
                ]
                if response_lines:
                    verified_responses.append(f"{path}: {clip(' '.join(response_lines))}")
    sections = []
    if verified_helpers:
        sections.append("VERIFIED API HELPERS:\n" + "\n".join(dict.fromkeys(verified_helpers)))
    if verified_responses:
        sections.append("VERIFIED RESPONSE DETAILS:\n" + "\n".join(dict.fromkeys(verified_responses)))
    if inspected_paths:
        sections.append("INSPECTED PATHS:\n" + "\n".join(dict.fromkeys(inspected_paths)))
    if created_paths:
        sections.append("CREATED FILES:\n" + "\n".join(dict.fromkeys(created_paths)))
    if remaining_tasks:
        sections.append("REMAINING TASKS / ERRORS:\n" + "\n".join(dict.fromkeys(remaining_tasks)))
    if sections:
        progress_summary += "\n\n" + "\n\n".join(sections)
    progress_summary = progress_summary[-SUMMARY_MAX_CHARS:]

    updated_prompt = original_prompt
    if progress_summary:
        updated_prompt += (
            "\n\nPROGRESS SUMMARY FROM EARLIER STEPS:\nUse this information to avoid repeating completed exploration.\n"
            + progress_summary
        )
    updated_messages = [{"role": "user", "content": updated_prompt}]
    for assistant_message, user_message in recent_cycles:
        updated_messages.append(assistant_message)
        updated_messages.append(user_message)
    logger.info("Context compacted | summarized_cycles=%s | retained_cycles=%s", len(old_cycles), len(recent_cycles))
    return updated_messages, progress_summary


class CodeAgent:
    def __init__(self, claude_client=None, tool_executor=execute_code_tool):
        self.claude_client = claude_client or ClaudeClient()
        self.tool_executor = tool_executor

    @staticmethod
    def _text(response):
        return "\n".join(
            getattr(block, "text", "")
            for block in getattr(response, "content", [])
            if getattr(block, "type", None) == "text"
        ).strip()

    @staticmethod
    def _result(text, calls):
        return {"agent": "CODE", "text": text, "tool_calls": calls, "usage": get_usage()}

    @staticmethod
    def _tools_for_phase(iteration, counted_calls, read_only_calls):
        """Exploration tools until the read-only budget is spent, then write tools only.

        The tools list is never empty: the history can contain tool_use/tool_result blocks,
        and the Messages API requires tools to be defined in that case.
        """
        implementation_phase = (
            iteration >= MAX_TOOL_CALLS - 1
            or counted_calls >= MAX_TOOL_CALLS - 3
            or read_only_calls >= MAX_READ_ONLY_TOOL_CALLS
        )
        if implementation_phase:
            return [tool for tool in CODE_TOOLS if tool["name"] in WRITE_TOOLS]
        return CODE_TOOLS

    def _complete_creation(self, created_files):
        """Build the final CREATE response locally, or return (None, 0) if the feature is incomplete.

        Mirrors the POC's build_creation_response. Returns (text, extra_tool_calls).
        """
        paths = [path.replace("\\", "/") for project, path in created_files if project == "frontend"]
        pages = [
            parts
            for parts in (p.split("/") for p in paths)
            if len(parts) >= 4
            and parts[:2] == ["src", "app"]
            and parts[2].startswith("ai_generated_")
            and parts[-1] == "page.tsx"
        ]
        if not pages:
            return None, 0
        feature_folder = pages[0][2]
        component_prefix = f"src/components/{feature_folder}/"
        components = [p for p in paths if p.startswith(component_prefix) and p.endswith((".tsx", ".jsx"))]
        extra_calls = 0
        created = list(paths)
        if not components:
            # Do not report completion until the matching component exists.
            return None, 0
        route_folder = feature_folder
        route = "/" + "/".join(pages[0][2:-1])
        frontend_root = _root("frontend")
        expected_page = frontend_root / "/".join(pages[0])
        expected_component = frontend_root / components[0]
        if not expected_page.is_file() or not expected_component.is_file():
            logger.warning(
                "CODE creation completion check failed | page=%s | component=%s", expected_page, expected_component
            )
            return None, extra_calls
        feature_name = re.sub(r"[^a-zA-Z0-9]+", " ", route_folder.removeprefix("ai_generated_")).strip().title()
        base_url = getattr(settings, "AI_FRONTEND_URL", "http://localhost:3000").rstrip("/")
        lines = [
            "Page generated successfully!",
            "",
            f"Your {feature_name} page has been created successfully.",
            "",
            "Created:",
        ]
        lines += [f"- {path}" for path in created]
        lines += ["", f"[Open {feature_name}]({base_url}{route})"]
        return "\n".join(lines), extra_calls

    def respond(self, message):
        if not isinstance(message, str) or not message.strip():
            raise ValueError("message must not be empty")
        task_type = classify_code_task(message)
        task_guidance = (
            "\n\nTASK TYPE: MODIFY. Locate and inspect the existing generated feature and its dependencies. "
            "Use update_file for the smallest necessary edits; do not create a new route or feature."
            if task_type == "MODIFY"
            else "\n\nTASK TYPE: CREATE. Create the new generated route page and required generated components "
            "with create_file."
        )
        original_prompt = message.strip() + task_guidance
        messages = [{"role": "user", "content": original_prompt}]
        calls = 0
        read_only_calls = 0
        uncounted_calls = 0
        progress_summary = ""
        read_cache = {}
        repeated_failures = {}
        created_files = []
        logger.info("CODE Agent started | task_type=%s", task_type)
        record_activity(stage="code", message="CODE Agent started", status="running")
        for iteration in range(MAX_TOOL_CALLS + 1):
            tools = self._tools_for_phase(iteration, calls - uncounted_calls, read_only_calls)
            allowed_tools = {tool["name"] for tool in tools}
            response = self.claude_client.send_message(
                messages=messages,
                system_prompt=CODE_AGENT_INSTRUCTIONS,
                max_tokens=settings.AI_CODE_MAX_TOKENS,
                purpose="CODE",
                tools=tools,
            )
            if getattr(response, "stop_reason", None) == "max_tokens":
                logger.warning("CODE response truncated by max_tokens; no tool calls executed")
                return self._result(TRUNCATED_RESPONSE_TEXT, calls)
            blocks = [block for block in getattr(response, "content", []) if getattr(block, "type", None) == "tool_use"]
            if not blocks:
                text = self._text(response)
                if not text:
                    raise RuntimeError("Claude returned an empty CODE response.")
                return self._result(text, calls)
            messages.append({"role": "assistant", "content": clean_assistant_content(response.content)})
            results = []
            for block in blocks:
                if block.name not in allowed_tools:
                    logger.warning("CODE tool not available in this phase | tool=%s", block.name)
                    result = {
                        "success": False,
                        "error": (
                            f"Tool '{block.name}' is not available in this phase. "
                            "Use only the provided tools; proceed with implementation."
                        ),
                    }
                elif calls >= MAX_TOOL_CALLS:
                    result = {"success": False, "error": "CODE tool-call limit reached."}
                elif (
                    block.name in READ_ONLY_TOOLS
                    and block.name not in UNCOUNTED_READ_TOOLS
                    and read_only_calls >= MAX_READ_ONLY_TOOL_CALLS
                ):
                    result = {
                        "success": False,
                        "error": (
                            "Read-only exploration budget reached. Use the information already "
                            "collected and proceed with implementation."
                        ),
                    }
                else:
                    logger.info("CODE tool execution started | tool=%s", block.name)
                    record_activity(stage="code_tool", message=f"CODE tool {block.name} started", status="running")
                    cache_key = (block.name, json.dumps(block.input, sort_keys=True, default=str))
                    if block.name in READ_ONLY_TOOLS and cache_key in read_cache:
                        logger.info("Using cached CODE tool result | tool=%s", block.name)
                        result = read_cache[cache_key]
                    else:
                        try:
                            result = {"success": True, "data": self.tool_executor(block.name, block.input)}
                        except CodeToolValidationError as error:
                            logger.warning("CODE tool validation failed | tool=%s | error=%s", block.name, error)
                            if block.name in WRITE_TOOLS:
                                return self._result(self._write_failure_text(block, error, created_files), calls + 1)
                            failure_key = (block.name, self._failure_category(block.name, block.input, error))
                            repeated_failures[failure_key] = repeated_failures.get(failure_key, 0) + 1
                            if repeated_failures[failure_key] >= 2:
                                logger.warning(
                                    "CODE repeated equivalent tool failure | tool=%s | category=%s",
                                    block.name,
                                    failure_key[1],
                                )
                                return self._result(
                                    "I could not safely complete the CODE request because "
                                    "equivalent file operations failed repeatedly.",
                                    calls + 1,
                                )
                            result = {"success": False, "error": str(error)}
                        except Exception as error:
                            if block.name in WRITE_TOOLS:
                                logger.exception("CODE write tool execution failed | tool=%s", block.name)
                                return self._result(self._write_failure_text(block, None, created_files), calls + 1)
                            failure_key = (block.name, self._failure_category(block.name, block.input, error))
                            repeated_failures[failure_key] = repeated_failures.get(failure_key, 0) + 1
                            if repeated_failures[failure_key] >= 2:
                                logger.warning(
                                    "CODE repeated equivalent tool failure | tool=%s | category=%s",
                                    block.name,
                                    failure_key[1],
                                )
                                return self._result(
                                    "I could not safely complete the CODE request because "
                                    "equivalent file operations failed repeatedly.",
                                    calls + 1,
                                )
                            logger.exception("CODE tool execution failed | tool=%s", block.name)
                            result = {"success": False, "error": "CODE tool execution failed safely."}
                    logger.info("CODE tool execution completed | tool=%s | success=%s", block.name, result["success"])
                    record_activity(
                        stage="code_tool",
                        message=f"CODE tool {block.name} {'completed' if result['success'] else 'failed'}",
                        status="completed" if result["success"] else "failed",
                    )
                    if not (block.name in READ_ONLY_TOOLS and cache_key in read_cache):
                        if block.name in UNCOUNTED_READ_TOOLS:
                            uncounted_calls += 1
                        else:
                            calls += 1
                    if result["success"] and block.name in READ_ONLY_TOOLS:
                        if block.name not in UNCOUNTED_READ_TOOLS:
                            read_only_calls += 1
                        read_cache[cache_key] = result
                    elif result["success"] and block.name == "create_file":
                        created_files.append((block.input.get("project"), block.input.get("relative_path", "")))
                results.append(
                    {
                        "type": "tool_result",
                        "tool_use_id": block.id,
                        "content": json.dumps(result),
                        "is_error": not result["success"],
                    }
                )
            if (
                task_type == "CREATE"
                and all(block.name == "create_file" for block in blocks)
                and all(not item["is_error"] for item in results)
            ):
                text, extra_calls = self._complete_creation(created_files)
                if text:
                    logger.info("CODE creation completed locally; skipping final Claude call")
                    return self._result(text, calls + extra_calls)
            messages.append({"role": "user", "content": results})
            messages, progress_summary = compact_conversation(messages, original_prompt, progress_summary)
        raise RuntimeError("CODE tool-call limit reached before a final response.")

    @staticmethod
    def _write_failure_text(block, error, created_files):
        reason = f" Reason: {error}" if error is not None else ""
        text = f"The {block.name} request could not be completed and was not retried.{reason}"
        if created_files:
            text += " Files already created: " + ", ".join(path for _, path in created_files) + "."
        return text

    @staticmethod
    def _failure_category(tool_name, arguments, error):
        text = str(error).lower()
        if "not a directory" in text:
            return "directory_required"
        if "file not found" in text or "too large" in text:
            return "file_unavailable"
        if "path" in text or "project" in text:
            return "invalid_path_or_project"
        return f"{tool_name}:execution_error"

    def safe_respond(self, message):
        try:
            return self.respond(message)
        except anthropic.APIError:
            logger.warning("CODE Claude request failed")
        except Exception:
            logger.exception("CODE Agent request failed")
        return {
            "agent": "CODE",
            "text": "The CODE request could not be completed safely.",
            "tool_calls": 0,
            "usage": get_usage(),
        }
