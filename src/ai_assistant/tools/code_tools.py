import difflib
import hashlib
import logging
import os
from pathlib import Path

from django.conf import settings

logger = logging.getLogger(__name__)


class CodeToolValidationError(ValueError):
    """Expected, safe-to-report CODE tool input validation failure."""


BLOCKED_PARTS = {
    ".git",
    "node_modules",
    "venv",
    ".venv",
    "__pycache__",
    ".next",
    # Package-manager stores, caches and data directories: never useful to Claude and very large.
    ".pnpm-store",
    ".pytest_cache",
    ".ruff_cache",
    ".mypy_cache",
    "htmlcov",
    "db-data",
}
TEXT_EXTENSIONS = {
    ".py",
    ".ts",
    ".tsx",
    ".js",
    ".jsx",
    ".json",
    ".md",
    ".txt",
    ".css",
    ".scss",
    ".html",
    ".yml",
    ".yaml",
    ".toml",
    ".mjs",
    ".cjs",
}
GENERATED_PREFIX = "ai_generated_"
FRONTEND_WRITE_EXTENSIONS = {".tsx", ".ts", ".jsx", ".js", ".css"}
BACKEND_WRITE_EXTENSIONS = {".py"}
# Backend locations Django or tooling loads automatically; generated files must never land here.
BACKEND_AUTOLOAD_PARTS = {"migrations", "management", "templatetags", "tests", "config", "ai_assistant"}
# Existing paths that must never be modified even via confirmed code updates.
PROTECTED_EXISTING_PARTS = {".git", "migrations", "db-data"}
PROTECTED_BACKEND_PREFIXES = (
    ("src", "ai_assistant", "claude", "configuration.py"),
    ("src", "ai_assistant", "tools", "code_tools.py"),
    ("src", "ai_assistant", "write"),
)
MAX_DIFF_LINES = 80
MAX_WRITE_CHARS = 60_000
MAX_FILE_SIZE = 100_000
MAX_FILE_CHARS = 12_000
MAX_LIST_ITEMS = 60
MAX_SEARCH_FILES = 3000
MAX_SEARCH_RESULTS = 30
MAX_SEARCH_SNIPPET_CHARS = 300

CODE_TOOLS = [
    {
        "name": "inspect_path",
        "description": (
            "Inspect a verified project-relative path and report whether it is a file, "
            "directory, or missing. Use this before list_files when the path type is unknown."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "project": {"type": "string", "enum": ["frontend", "backend"]},
                "relative_path": {
                    "type": "string",
                    "description": "Path relative to the selected project root; never absolute.",
                },
            },
            "required": ["project", "relative_path"],
        },
    },
    {
        "name": "list_files",
        "description": (
            "List entries in a verified project-relative directory. Use '.' or a directory "
            "such as src/app; never pass a file path."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "project": {"type": "string", "enum": ["frontend", "backend"]},
                "relative_path": {
                    "type": "string",
                    "description": "Directory relative to the selected project root; use '.' for the root.",
                },
            },
            "required": ["project", "relative_path"],
        },
    },
    {
        "name": "search_files",
        "description": (
            "Search filenames inside a project-relative directory. relative_path is optional and must be a directory."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "project": {"type": "string", "enum": ["frontend", "backend"]},
                "query": {"type": "string"},
                "relative_path": {
                    "type": "string",
                    "description": "Optional directory relative to the selected project root.",
                },
            },
            "required": ["project", "query"],
        },
    },
    {
        "name": "search_content",
        "description": (
            "Search text files for source content inside a project-relative directory. "
            "Verify helper paths before reading files."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "project": {"type": "string", "enum": ["frontend", "backend"]},
                "query": {"type": "string"},
                "relative_path": {
                    "type": "string",
                    "description": "Optional directory relative to the selected project root.",
                },
            },
            "required": ["project", "query"],
        },
    },
    {
        "name": "read_file",
        "description": "Read a bounded text file using a verified project-relative file path returned by discovery.",
        "input_schema": {
            "type": "object",
            "properties": {
                "project": {"type": "string", "enum": ["frontend", "backend"]},
                "relative_path": {
                    "type": "string",
                    "description": "File relative to the selected project root; never absolute.",
                },
            },
            "required": ["project", "relative_path"],
        },
    },
    {
        "name": "read_file_range",
        "description": "Read a bounded line range.",
        "input_schema": {
            "type": "object",
            "properties": {
                "project": {"type": "string", "enum": ["frontend", "backend"]},
                "relative_path": {"type": "string"},
                "start_line": {"type": "integer"},
                "end_line": {"type": "integer"},
            },
            "required": ["project", "relative_path", "start_line", "end_line"],
        },
    },
    {
        "name": "create_file",
        "description": "Create an AI-generated feature file.",
        "input_schema": {
            "type": "object",
            "properties": {
                "project": {"type": "string", "enum": ["frontend", "backend"]},
                "relative_path": {"type": "string"},
                "content": {"type": "string"},
            },
            "required": ["project", "relative_path", "content"],
        },
    },
    {
        "name": "update_file",
        "description": "Update an existing AI-generated feature file.",
        "input_schema": {
            "type": "object",
            "properties": {
                "project": {"type": "string", "enum": ["frontend", "backend"]},
                "relative_path": {"type": "string"},
                "content": {"type": "string"},
            },
            "required": ["project", "relative_path", "content"],
        },
    },
    {
        "name": "propose_file_update",
        "description": (
            "Propose a minimal update to an existing non-generated frontend or backend file. "
            "Never writes to disk; stages a diff preview for explicit user confirmation. "
            "Requires target (exact unique snippet) + replacement; full-file content is rejected."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "project": {"type": "string", "enum": ["frontend", "backend"]},
                "relative_path": {"type": "string"},
                "target": {
                    "type": "string",
                    "description": "Exact existing snippet to replace (must match uniquely in the file).",
                },
                "replacement": {
                    "type": "string",
                    "description": "Replacement text for the target snippet.",
                },
                "summary": {
                    "type": "string",
                    "description": "Short 1-sentence description of what this edit changes.",
                },
            },
            "required": ["project", "relative_path", "target", "replacement", "summary"],
        },
    },
]


def _root(project):
    if project == "backend":
        return Path(settings.ROOT_DIR).resolve()
    if project == "frontend":
        return Path(
            getattr(settings, "AI_FRONTEND_PATH", Path(settings.ROOT_DIR).parent / "apt-utility-website")
        ).resolve()
    raise CodeToolValidationError("Invalid project.")


def _path(project, relative_path):
    if not isinstance(relative_path, str) or not relative_path.strip():
        raise CodeToolValidationError(
            "A relative_path is required. Use a project-relative path; generated frontend "
            "pages use src/app/ai_generated_<feature>/page.tsx."
        )
    root = _root(project)
    target = (root / relative_path).resolve()
    if not target.is_relative_to(root) or any(
        part in BLOCKED_PARTS or part == ".env" or part.startswith(".env.") for part in target.relative_to(root).parts
    ):
        raise CodeToolValidationError("Access to this path is not allowed.")
    return root, target


def _allowed(path):
    return (
        path.name != ".env"
        and not path.name.startswith(".env.")
        and not any(part in BLOCKED_PARTS for part in path.parts)
    )


def _require_text_file(path):
    if path.suffix.lower() not in TEXT_EXTENSIONS:
        raise CodeToolValidationError("Unsupported file type. Only text and source files can be read.")


def _iter_search_files(directory):
    """Yield candidate files, pruning blocked directories instead of walking into them."""
    for current, directories, files in os.walk(directory):
        directories[:] = sorted(
            item
            for item in directories
            if item not in BLOCKED_PARTS and item != ".env" and not item.startswith(".env.")
        )
        for file_name in sorted(files):
            path = Path(current) / file_name
            if path.is_symlink() or not _allowed(path):
                continue
            yield path


def _reject_symlink(target):
    if target.is_symlink():
        raise CodeToolValidationError("Symlink paths cannot be accessed or modified.")


def _require_non_empty_content(name, content):
    if not isinstance(content, str):
        raise CodeToolValidationError(f"{name} requires a string content argument.")
    if not content.strip():
        raise CodeToolValidationError(f"{name} cannot write empty content or wipe a file.")
    if len(content) > MAX_WRITE_CHARS:
        raise CodeToolValidationError(f"{name} content is too large (limit {MAX_WRITE_CHARS} characters).")


def _text_sha256(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _bounded_diff(original, updated, relative_path):
    diff_lines = list(
        difflib.unified_diff(
            original.splitlines(),
            updated.splitlines(),
            fromfile=f"a/{relative_path}",
            tofile=f"b/{relative_path}",
            lineterm="",
        )
    )
    if not diff_lines:
        return ""
    if len(diff_lines) > MAX_DIFF_LINES:
        return "\n".join(diff_lines[:MAX_DIFF_LINES]) + f"\n... ({len(diff_lines) - MAX_DIFF_LINES} more lines)"
    return "\n".join(diff_lines)


def validate_existing_update_target(project, relative_path):
    """Validate that an existing codebase file is eligible for a confirmed update."""
    root, target = _path(project, relative_path)
    _reject_symlink(target)
    if not target.is_file():
        raise CodeToolValidationError("Target file does not exist.")
    relative = target.relative_to(root).parts
    if any(part in PROTECTED_EXISTING_PARTS or part == ".env" or part.startswith(".env.") for part in relative):
        raise CodeToolValidationError("Modifying protected paths is not allowed.")
    if project == "backend" and any(relative[: len(prefix)] == prefix for prefix in PROTECTED_BACKEND_PREFIXES):
        raise CodeToolValidationError("Modifying protected AI guardrail or credential files is not allowed.")
    allowed_extensions = FRONTEND_WRITE_EXTENSIONS if project == "frontend" else BACKEND_WRITE_EXTENSIONS
    if target.suffix.lower() not in allowed_extensions:
        raise CodeToolValidationError("Unsupported file extension for existing codebase updates.")
    return root, target, relative


def _validate_create_path(project, relative):
    """Allow creation only inside dedicated ai_generated_* feature locations."""
    if not relative:
        raise CodeToolValidationError("A file path is required.")
    directories, file_name = relative[:-1], relative[-1]
    suffix = Path(file_name).suffix.lower()
    in_generated_directory = any(part.startswith(GENERATED_PREFIX) for part in directories)
    if project == "frontend":
        is_route_page = (
            len(relative) >= 4
            and relative[:2] == ("src", "app")
            and relative[2].startswith(GENERATED_PREFIX)
            and file_name == "page.tsx"
        )
        allowed = relative[0] == "src" and (
            is_route_page
            or (
                in_generated_directory
                and file_name.startswith(GENERATED_PREFIX)
                and suffix in FRONTEND_WRITE_EXTENSIONS
            )
        )
    elif project == "backend":
        allowed = (
            relative[0] == "src"
            and in_generated_directory
            and file_name.startswith(GENERATED_PREFIX)
            and suffix in BACKEND_WRITE_EXTENSIONS
            and not any(part in BACKEND_AUTOLOAD_PARTS for part in directories)
        )
    else:
        allowed = False
    if not allowed:
        raise CodeToolValidationError(
            "Only AI-generated feature files may be created: frontend src/app/ai_generated_<feature>/page.tsx, "
            "or files named ai_generated_* inside an ai_generated_<feature> folder under src/ "
            "(backend: .py files outside migrations, management, tests and config)."
        )


def _resolve_proposed_content(original, arguments):
    """Build updated file content strictly from a targeted snippet replacement."""
    if "content" in arguments:
        raise CodeToolValidationError(
            "propose_file_update does not accept full-file content; use target and replacement instead."
        )
    target_text = arguments.get("target")
    replacement_text = arguments.get("replacement")
    if not isinstance(target_text, str) or not target_text:
        raise CodeToolValidationError("propose_file_update requires a non-empty target snippet.")
    if not isinstance(replacement_text, str):
        raise CodeToolValidationError("propose_file_update requires a string replacement.")
    if len(replacement_text) > MAX_WRITE_CHARS:
        raise CodeToolValidationError(f"propose_file_update replacement is too large (limit {MAX_WRITE_CHARS} chars).")
    occurrences = original.count(target_text)
    if occurrences == 0:
        raise CodeToolValidationError("propose_file_update target snippet was not found in the file.")
    if occurrences > 1:
        raise CodeToolValidationError(
            "propose_file_update target snippet matched multiple places; include more surrounding lines."
        )
    updated = original.replace(target_text, replacement_text, 1)
    if not updated.strip():
        raise CodeToolValidationError("propose_file_update cannot produce an empty file.")
    return updated


def execute_code_tool(name, arguments):
    project = arguments.get("project")
    content = None
    if name in {"create_file", "update_file"}:
        content = arguments.get("content")
        _require_non_empty_content(name, content)
    root, target = _path(project, arguments.get("relative_path", "."))
    _reject_symlink(target)
    if name == "inspect_path":
        relative = str(target.relative_to(root)) or "."
        if not target.exists():
            return {"path": relative, "exists": False, "type": "missing"}
        return {"path": relative, "exists": True, "type": "directory" if target.is_dir() else "file"}
    if name == "list_files":
        if not target.is_dir():
            relative = target.relative_to(root)
            parent = relative.parent or "."
            raise CodeToolValidationError(
                f"The requested path '{relative}' is not a directory. Use read_file for this "
                f"file, or list_files on its parent directory '{parent}'."
            )
        return (
            "\n".join(
                sorted(item.name + ("/" if item.is_dir() else "") for item in target.iterdir() if _allowed(item))[
                    :MAX_LIST_ITEMS
                ]
            )
            or "Directory is empty."
        )
    if name in {"search_files", "search_content"}:
        if name == "search_files" and target.exists() and not target.is_dir():
            raise CodeToolValidationError(
                "Search path must be a directory. Use the containing directory, then read the matching file separately."
            )
        query = arguments.get("query", "").strip().lower()
        if not query:
            raise CodeToolValidationError("Search query cannot be empty.")
        matches = []
        examined = 0
        capped = False
        single_file = name == "search_content" and target.is_file()
        candidates = (target,) if single_file else (_iter_search_files(target) if target.is_dir() else ())
        for path in candidates:
            try:
                if name == "search_content" and (
                    path.suffix.lower() not in TEXT_EXTENSIONS or path.stat().st_size > MAX_FILE_SIZE
                ):
                    continue
                examined += 1
                if examined > MAX_SEARCH_FILES:
                    capped = True
                    break
                if name == "search_files":
                    if query in path.name.lower():
                        matches.append(f"FILE: {path.relative_to(root)}")
                else:
                    lines = path.read_text(encoding="utf-8", errors="ignore").splitlines()
                    for number, line in enumerate(lines, 1):
                        if query in line.lower():
                            if single_file:
                                start_idx = max(0, number - 6)
                                end_idx = min(len(lines), number + 5)
                                snippet = "\n".join(
                                    f"  {n}: {lines[n - 1][:MAX_SEARCH_SNIPPET_CHARS]}"
                                    for n in range(start_idx + 1, end_idx + 1)
                                )
                                matches.append(f"{path.relative_to(root)} (around line {number}):\n{snippet}")
                                if len(matches) >= 5:
                                    break
                            else:
                                snippet = line.strip()[:MAX_SEARCH_SNIPPET_CHARS]
                                matches.append(f"{path.relative_to(root)}: line {number}: {snippet}")
                                break
            except OSError:
                continue
            if len(matches) >= MAX_SEARCH_RESULTS:
                break
        if capped:
            matches.append(
                f"[Search stopped after {MAX_SEARCH_FILES} files; narrow relative_path for complete results.]"
            )
        return "\n".join(matches) or f"No matches found for '{query}'."
    if name == "read_file":
        if not target.is_file() or target.stat().st_size > MAX_FILE_SIZE:
            raise CodeToolValidationError("File not found or too large. Use a verified project-relative file path.")
        _require_text_file(target)
        content = target.read_text(encoding="utf-8", errors="replace")
        if len(content) > MAX_FILE_CHARS:
            shown_lines = content[:MAX_FILE_CHARS].count("\n") + 1
            total_lines = content.count("\n") + 1
            content = (
                content[:MAX_FILE_CHARS]
                + f"\n\n[File content truncated (showing lines 1-{shown_lines} of {total_lines}). "
                "Use search_content on this file or read_file_range to inspect specific sections.]"
            )
        return content
    if name == "read_file_range":
        start, end = arguments["start_line"], arguments["end_line"]
        if not target.is_file() or start < 1 or end < start or end - start > 300:
            raise CodeToolValidationError("Invalid file or line range.")
        _require_text_file(target)
        lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
        return "\n".join(f"{n}: {line}" for n, line in enumerate(lines[start - 1 : end], start))
    if name == "create_file":
        relative = target.relative_to(root).parts
        _validate_create_path(project, relative)
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            # Exclusive creation: the filesystem, not a prior exists() check, guarantees no overwrite.
            with open(target, "x", encoding="utf-8") as stream:
                stream.write(content)
        except FileExistsError:
            raise CodeToolValidationError("File already exists.") from None
        return f"Created file: {target}"
    if name == "update_file":
        relative = target.relative_to(root).parts
        if not (
            len(relative) >= 3
            and relative[0] == "src"
            and relative[1] in {"app", "components"}
            and relative[2].startswith("ai_generated_")
            and target.suffix.lower() in FRONTEND_WRITE_EXTENSIONS
            and target.is_file()
        ):
            raise CodeToolValidationError("Only generated feature files may be modified.")
        target.write_text(content, encoding="utf-8")
        return f"Updated file: {target}"
    if name == "propose_file_update":
        summary = str(arguments.get("summary") or "").strip()
        if not summary:
            raise CodeToolValidationError("propose_file_update requires a short summary.")
        _, target, relative = validate_existing_update_target(project, arguments.get("relative_path"))
        rel_str = "/".join(relative)
        original = target.read_text(encoding="utf-8", errors="replace")
        proposed_content = _resolve_proposed_content(original, arguments)
        diff_preview = _bounded_diff(original, proposed_content, rel_str)
        if not diff_preview:
            raise CodeToolValidationError("Proposed content is identical to the existing file.")
        return {
            "staged": True,
            "action_kind": "code_update",
            "project_id": 0,
            "project": project,
            "relative_path": rel_str,
            "expected_sha256": _text_sha256(original),
            "new_content": proposed_content,
            "diff_preview": diff_preview,
            "summary": summary,
            "mutates_data": True,
        }
    raise CodeToolValidationError("Unknown CODE tool.")
