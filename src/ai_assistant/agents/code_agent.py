import json
import logging
import re

import anthropic
from django.conf import settings

from src.ai_assistant.activity import record_activity
from src.ai_assistant.claude.client import ClaudeClient
from src.ai_assistant.claude.token_tracking import get_usage
from src.ai_assistant.instructions import load_instruction
from src.ai_assistant.tools.code_tools import CODE_TOOLS, CodeToolValidationError, _path, _root, execute_code_tool
from src.ai_assistant.write.confirmation_state import ConfirmationState
from src.ai_assistant.write.previews import prepare_code_update_preview
from src.ai_assistant.write.response_formats import format_code_update_preview

logger = logging.getLogger(__name__)
CODE_AGENT_INSTRUCTIONS = (
    load_instruction("code_agent.md")
    + "\n\nPROJECT MAP (already provided here; use it for frontend exploration and do not try to read it with tools):\n"
    + load_instruction("project_map.md")
    + "\n\nBACKEND PROJECT MAP (already provided here; use it for backend exploration):\n"
    + load_instruction("backend_project_map.md")
)
MAX_TOOL_CALLS = 8
MAX_READ_ONLY_TOOL_CALLS = 5
READ_ONLY_TOOLS = {"inspect_path", "list_files", "search_files", "search_content", "read_file", "read_file_range"}
WRITE_TOOLS = {"create_file", "update_file", "propose_file_update"}
FILE_READ_TOOLS = {"read_file", "read_file_range"}
# Cheap path checks: they use neither MAX_TOOL_CALLS nor the exploration budget; MAX_UNCOUNTED_TOOL_CALLS bounds them.
UNCOUNTED_READ_TOOLS = {"inspect_path", "list_files"}
MAX_UNCOUNTED_TOOL_CALLS = 8
SUMMARY_RESULT_CHARS = 400  # search hits, listings, path checks
SUMMARY_FILE_CHARS = 800  # condensed content of a non-API file (e.g. one usage example)
SUMMARY_API_FILE_CHARS = 1500  # condensed content of an API helper under src/lib/api/ (signatures and types)
SUMMARY_ERROR_CHARS = 200
SUMMARY_MAX_CHARS = 6000  # the POC's own comment says 6000 even though its code trimmed to 2500
SUMMARY_PINNED_PREFIXES = ("CREATED", "UPDATED", "ERROR")
TRUNCATED_RESPONSE_TEXT = (
    "The CODE response reached its output limit before the implementation was complete. "
    "No incomplete tool calls were executed and no files were written from it. "
    "Please make the request more specific or split it into smaller parts."
)


def _is_destructive_delete_request(user_request):
    """Block requests asking to delete/wipe existing codebase files while allowing UI Delete-button prompts."""
    cleaned = re.sub(
        r"\b(?:bulk\s+)?delete\s+(?:button|btn|icon|option|action|feature|modal|dialog|ui)\b",
        "",
        user_request.strip(),
        flags=re.IGNORECASE,
    )
    return bool(
        re.search(
            r"\b(?:delete|remove|erase|wipe|drop)\b"
            r"(?:\s+(?:the|all|this|that|my|existing|any))*"
            r"\s+(?:file|files|code|codebase|repo|repository|folder|directory|module|"
            r"[\w./-]+\.(?:py|tsx?|jsx?|css|scss|html|json|md))\b",
            cleaned,
            re.IGNORECASE,
        )
    )


def classify_code_task(user_request):
    """Classify edit-oriented requests without an additional model call (POC behavior)."""
    if re.search(
        r"\b(modif(?:y|ying|ied)|update|fix|bug|existing|change|correct|repair|edit|rename|refactor|"
        r"replace|insert|append|patch|comment|docstring)\b",
        user_request,
        re.IGNORECASE,
    ):
        return "MODIFY"
    if re.search(
        r"\badd\b.*\b(?:in|to|into|above|below|on)\b.*\.(?:tsx?|jsx?|py|css|scss|json|md)\b",
        user_request,
        re.IGNORECASE,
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


def _condense(text, limit):
    """Drop blank lines and trailing spaces, then clip. Never emits a blank line (blocks are blank-line separated)."""
    lines = [line.rstrip() for line in str(text).splitlines() if line.strip()]
    return "\n".join(lines)[:limit]


def _result_payload(result):
    """Decode a tool_result's JSON envelope; return (success_data, error_text, is_cached_reference)."""
    content = _get_value(result, "content", "")
    try:
        envelope = json.loads(content) if isinstance(content, str) else content
    except ValueError:
        return content, None, False
    if isinstance(envelope, dict) and "success" in envelope:
        if envelope["success"]:
            return envelope.get("data"), None, bool(envelope.get("cached"))
        return None, envelope.get("error", "tool failed"), False
    return envelope, None, False


def _summary_limit(tool_name, path):
    if tool_name == "read_file" and path.startswith("src/lib/api/"):
        return SUMMARY_API_FILE_CHARS
    return SUMMARY_FILE_CHARS


def _file_stamp(arguments):
    """(mtime_ns, size) of the file a read targets, or None when it cannot be determined."""
    if not isinstance(arguments, dict):
        return None
    try:
        stat = _path(arguments.get("project"), arguments.get("relative_path"))[1].stat()
    except Exception:
        return None
    return stat.st_mtime_ns, stat.st_size


def _in_conversation(messages, pending_results, tool_use_id):
    """True when the tool_result with this id is still part of the request Claude will receive."""
    for message in [*messages, {"content": pending_results}]:
        content = message["content"]
        if isinstance(content, list) and any(
            _get_value(item, "type") == "tool_result" and _get_value(item, "tool_use_id") == tool_use_id
            for item in content
        ):
            return True
    return False


def _summary_holds_full_file(progress_summary, tool_name, arguments, data):
    """True when the retained summary contains this file's complete (unclipped) condensed content."""
    path = str(arguments.get("relative_path") or ".")
    if len(_condense(data, 10**9)) > _summary_limit(tool_name, path):
        return False
    return _summary_block(tool_name, arguments, data, None) in progress_summary


def _cached_read_reply(entry, stamp, messages, pending_results, progress_summary, tool_name, arguments):
    """A short reply for a repeated file read, or None when a fresh read is required.

    Reuse requires the file to be unchanged and its full content to still reach Claude, either as the
    original tool_result still in the conversation or complete inside the compaction summary.
    """
    if entry["stamp"] != stamp:
        return None  # the file changed (or cannot be checked now but could before): read it again
    if _in_conversation(messages, pending_results, entry["tool_use_id"]):
        note = "Already read earlier and unchanged; its full content is in that earlier tool result."
    elif _summary_holds_full_file(progress_summary, tool_name, arguments, entry["result"].get("data")):
        note = "Already read earlier and unchanged; its full content is in the PROGRESS SUMMARY above."
    else:
        return None  # the content was compacted away or clipped: do not pretend it is still available
    return {"success": True, "cached": True, "data": f"[Cached read] {note} Do not read it again."}


def _summary_block(tool_name, arguments, data, error):
    """One compact, self-describing summary block for a completed tool call (first line is its identity)."""
    arguments = arguments if isinstance(arguments, dict) else {}
    path = str(arguments.get("relative_path") or ".")
    if error is not None:
        return f"ERROR {tool_name} {path}\n{_condense(error, SUMMARY_ERROR_CHARS)}"
    if tool_name == "create_file":
        return f"CREATED {path}"
    if tool_name == "update_file":
        return f"UPDATED {path}"
    if tool_name == "read_file":
        return f"FILE {path}\n{_condense(data, _summary_limit(tool_name, path))}"
    if tool_name == "read_file_range":
        span = f"{arguments.get('start_line')}-{arguments.get('end_line')}"
        return f"FILE {path} lines {span}\n{_condense(data, _summary_limit(tool_name, path))}"
    if tool_name in {"search_files", "search_content"}:
        return f"{tool_name.upper()} {arguments.get('query')!r} in {path}\n{_condense(data, SUMMARY_RESULT_CHARS)}"
    if tool_name == "list_files":
        return f"DIR {path}\n{_condense(data, SUMMARY_RESULT_CHARS)}"
    if tool_name == "inspect_path":
        return f"PATH {path}\n{_condense(json.dumps(data, default=str), SUMMARY_RESULT_CHARS)}"
    return f"{tool_name} {path}\n{_condense(json.dumps(data, default=str), SUMMARY_RESULT_CHARS)}"


def _merge_summary(existing, new_blocks, limit=SUMMARY_MAX_CHARS):
    """Add blocks to the summary: a repeated item replaces its older copy; the oldest whole blocks go first."""
    blocks = [block for block in existing.split("\n\n") if block.strip()]
    for block in new_blocks:
        header = block.split("\n", 1)[0]
        blocks = [item for item in blocks if item.split("\n", 1)[0] != header]
        blocks.append(block)
    while len(blocks) > 1 and len("\n\n".join(blocks)) > limit:
        # Prefer dropping exploration output over the record of writes and errors.
        index = next((i for i, item in enumerate(blocks) if not item.startswith(SUMMARY_PINNED_PREFIXES)), 0)
        blocks.pop(index)
    return "\n\n".join(blocks)[-limit:]


def compact_conversation(messages, original_prompt, progress_summary, keep_recent_cycles=3):
    """Summarize older completed tool cycles; keep the original request and the latest cycle.

    A cycle is one assistant tool_use message followed by its user tool_result message.
    Whole cycles are either summarized or kept, so tool_use/tool_result pairs never split.
    Summaries keep condensed file contents (API contracts, usage examples), search hits and
    directory listings, not just file names, so Claude does not need to re-read them.
    """
    conversation = messages[1:]
    if len(conversation) % 2 != 0:
        return messages, progress_summary
    cycles = [(conversation[i], conversation[i + 1]) for i in range(0, len(conversation), 2)]
    if len(cycles) <= keep_recent_cycles:
        return messages, progress_summary
    old_cycles = cycles[:-keep_recent_cycles]
    recent_cycles = cycles[-keep_recent_cycles:]

    new_blocks = []
    for assistant_message, user_message in old_cycles:
        tool_calls = {}
        for block in assistant_message["content"]:
            if _get_value(block, "type") == "tool_use":
                tool_calls[_get_value(block, "id")] = (_get_value(block, "name"), _get_value(block, "input", {}))
        for result in user_message["content"]:
            tool_info = tool_calls.get(_get_value(result, "tool_use_id"))
            if not tool_info:
                continue
            data, error, cached_reference = _result_payload(result)
            if cached_reference:
                continue  # a pointer to content summarized elsewhere; it must not overwrite that summary
            if _get_value(result, "is_error", False) and error is None:
                error = data if data else "tool failed"
            new_blocks.append(_summary_block(tool_info[0], tool_info[1], data, error))
    progress_summary = _merge_summary(progress_summary, new_blocks)

    updated_prompt = original_prompt
    if progress_summary:
        updated_prompt += (
            "\n\nPROGRESS SUMMARY FROM EARLIER STEPS:\n"
            "Use this information to avoid repeating completed exploration. File contents are condensed "
            "(long files are clipped); re-read a file only if a detail you need is missing.\n" + progress_summary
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
    def _result(text, calls, *, preview_url=None, preview_title=None, action=None):
        result = {"agent": "CODE", "text": text, "tool_calls": calls, "usage": get_usage()}
        if preview_url:
            result["preview_url"] = preview_url
            result["preview_title"] = preview_title
        if action is not None:
            result["action"] = action
        return result

    @staticmethod
    def _tools_for_phase(iteration, counted_calls, read_only_calls, task_type="CREATE"):
        """Exploration tools until the read-only budget is spent, then write tools (plus file reads for MODIFY).

        The tools list is never empty: the history can contain tool_use/tool_result blocks,
        and the Messages API requires tools to be defined in that case.
        """
        implementation_phase = (
            iteration >= MAX_TOOL_CALLS - 1
            or counted_calls >= MAX_TOOL_CALLS - 3
            or read_only_calls >= MAX_READ_ONLY_TOOL_CALLS
        )
        if implementation_phase:
            allowed = set(WRITE_TOOLS)
            if task_type == "MODIFY":
                allowed |= FILE_READ_TOOLS | {"search_content"}
            return [tool for tool in CODE_TOOLS if tool["name"] in allowed]
        return CODE_TOOLS

    def _complete_creation(self, created_files):
        """Build the final CREATE response locally, or return None if the feature is incomplete."""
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
            return None
        feature_folder = pages[0][2]
        component_prefix = f"src/components/{feature_folder}/"
        components = [p for p in paths if p.startswith(component_prefix) and p.endswith((".tsx", ".jsx"))]
        created = list(paths)
        if not components:
            # Do not report completion until the matching component exists.
            return None
        route = "/" + "/".join(pages[0][2:-1])
        frontend_root = _root("frontend")
        expected_page = frontend_root / "/".join(pages[0])
        expected_component = frontend_root / components[0]
        if not expected_page.is_file() or not expected_component.is_file():
            logger.warning(
                "CODE creation completion check failed | page=%s | component=%s", expected_page, expected_component
            )
            return None
        feature_name = re.sub(r"[^a-zA-Z0-9]+", " ", feature_folder.removeprefix("ai_generated_")).strip().title()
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
        return {
            "text": "\n".join(lines),
            "preview_url": f"{base_url}{route}",
            "preview_title": feature_name,
        }

    def respond(self, message):
        if not isinstance(message, str) or not message.strip():
            raise ValueError("message must not be empty")
        if _is_destructive_delete_request(message):
            logger.warning("Blocked destructive CODE delete request")
            return self._result(
                "Deleting existing codebase files is strictly prohibited. "
                "I can inspect code, create new ai_generated_ features, or propose confirmed updates.",
                0,
            )
        task_type = classify_code_task(message)
        task_guidance = (
            "\n\nTASK TYPE: MODIFY. Locate and inspect the target file and its dependencies. "
            "Use update_file only for existing ai_generated_ files; for any other existing codebase file, "
            "call propose_file_update with target + replacement (exact unique snippet) so the user can "
            "review and confirm the diff without regenerating the whole file."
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
        staged_code_update = None
        logger.info("CODE Agent started | task_type=%s", task_type)
        record_activity(stage="code", message="CODE Agent started", status="running")
        for iteration in range(MAX_TOOL_CALLS + 1):
            tools = self._tools_for_phase(iteration, calls, read_only_calls, task_type=task_type)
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
                if staged_code_update is not None:
                    return self._finalize_staged_code_update(staged_code_update, calls)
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
                elif block.name in UNCOUNTED_READ_TOOLS and uncounted_calls >= MAX_UNCOUNTED_TOOL_CALLS:
                    result = {
                        "success": False,
                        "error": "Path-check limit reached. Use the information already collected.",
                    }
                elif (
                    block.name in READ_ONLY_TOOLS
                    and block.name not in UNCOUNTED_READ_TOOLS
                    and not (task_type == "MODIFY" and block.name in (FILE_READ_TOOLS | {"search_content"}))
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
                    entry = read_cache.get(cache_key) if block.name in READ_ONLY_TOOLS else None
                    stamp = _file_stamp(block.input) if block.name in FILE_READ_TOOLS else None
                    cache_hit = False
                    if entry is not None and block.name in FILE_READ_TOOLS:
                        result = _cached_read_reply(
                            entry, stamp, messages, results, progress_summary, block.name, block.input
                        )
                        cache_hit = result is not None
                    elif entry is not None:
                        result = entry["result"]
                        cache_hit = True
                    if cache_hit:
                        logger.info("Using cached CODE tool result | tool=%s", block.name)
                    elif block.name == "propose_file_update" and staged_code_update is not None:
                        result = {
                            "success": False,
                            "error": "Only one existing-file update can be proposed per request.",
                        }
                    else:
                        try:
                            tool_output = self.tool_executor(block.name, block.input)
                            if (
                                block.name == "propose_file_update"
                                and isinstance(tool_output, dict)
                                and tool_output.get("staged")
                            ):
                                staged_code_update = tool_output
                                result = {
                                    "success": True,
                                    "data": {
                                        "staged": True,
                                        "project": tool_output["project"],
                                        "relative_path": tool_output["relative_path"],
                                        "summary": tool_output["summary"],
                                    },
                                }
                            else:
                                result = {"success": True, "data": tool_output}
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
                    if not cache_hit:
                        if block.name in UNCOUNTED_READ_TOOLS:
                            uncounted_calls += 1
                        else:
                            calls += 1
                    if result["success"] and block.name in READ_ONLY_TOOLS:
                        if block.name not in UNCOUNTED_READ_TOOLS:
                            read_only_calls += 1
                        if not cache_hit:
                            read_cache[cache_key] = {"result": result, "tool_use_id": block.id, "stamp": stamp}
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
            if staged_code_update is not None and all(not item["is_error"] for item in results):
                logger.info("CODE update staged locally; skipping final Claude call")
                return self._finalize_staged_code_update(staged_code_update, calls)
            if (
                task_type == "CREATE"
                and all(block.name == "create_file" for block in blocks)
                and all(not item["is_error"] for item in results)
            ):
                completion = self._complete_creation(created_files)
                if completion:
                    logger.info("CODE creation completed locally; skipping final Claude call")
                    return self._result(
                        completion["text"],
                        calls,
                        preview_url=completion["preview_url"],
                        preview_title=completion["preview_title"],
                    )
            messages.append({"role": "user", "content": results})
            messages, progress_summary = compact_conversation(messages, original_prompt, progress_summary)
        raise RuntimeError("CODE tool-call limit reached before a final response.")

    def _finalize_staged_code_update(self, staged_code_update, calls):
        """Persist confirmation state and return the diff preview without an extra model round-trip."""
        preview = prepare_code_update_preview(
            project=staged_code_update["project"],
            relative_path=staged_code_update["relative_path"],
            new_content=staged_code_update["new_content"],
            expected_sha256=staged_code_update["expected_sha256"],
            diff_preview=staged_code_update["diff_preview"],
            summary=staged_code_update["summary"],
        )
        action = ConfirmationState().create(preview)
        return self._result(format_code_update_preview(preview), calls, action=action)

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
