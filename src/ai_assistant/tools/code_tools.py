import logging
from pathlib import Path

from django.conf import settings

logger = logging.getLogger(__name__)

BLOCKED_PARTS = {".git", "node_modules", "venv", ".venv", "__pycache__", ".next"}
TEXT_EXTENSIONS = {".py", ".ts", ".tsx", ".js", ".jsx", ".json", ".md", ".txt", ".css", ".scss", ".html", ".yml", ".yaml", ".toml"}
MAX_FILE_SIZE = 100_000
MAX_FILE_CHARS = 12_000
MAX_LIST_ITEMS = 60
MAX_SEARCH_FILES = 3000
MAX_SEARCH_RESULTS = 30
MAX_SEARCH_SNIPPET_CHARS = 300

CODE_TOOLS = [
    {"name": "list_files", "description": "List files in a project folder.", "input_schema": {"type": "object", "properties": {"project": {"type": "string", "enum": ["frontend", "backend"]}, "relative_path": {"type": "string"}}, "required": ["project", "relative_path"]}},
    {"name": "search_files", "description": "Search filenames inside a project.", "input_schema": {"type": "object", "properties": {"project": {"type": "string", "enum": ["frontend", "backend"]}, "query": {"type": "string"}, "relative_path": {"type": "string"}}, "required": ["project", "query"]}},
    {"name": "search_content", "description": "Search text files for source content.", "input_schema": {"type": "object", "properties": {"project": {"type": "string", "enum": ["frontend", "backend"]}, "query": {"type": "string"}, "relative_path": {"type": "string"}}, "required": ["project", "query"]}},
    {"name": "read_file", "description": "Read a bounded text file.", "input_schema": {"type": "object", "properties": {"project": {"type": "string", "enum": ["frontend", "backend"]}, "relative_path": {"type": "string"}}, "required": ["project", "relative_path"]}},
    {"name": "read_file_range", "description": "Read a bounded line range.", "input_schema": {"type": "object", "properties": {"project": {"type": "string", "enum": ["frontend", "backend"]}, "relative_path": {"type": "string"}, "start_line": {"type": "integer"}, "end_line": {"type": "integer"}}, "required": ["project", "relative_path", "start_line", "end_line"]}},
    {"name": "create_file", "description": "Create an AI-generated feature file.", "input_schema": {"type": "object", "properties": {"project": {"type": "string", "enum": ["frontend", "backend"]}, "relative_path": {"type": "string"}, "content": {"type": "string"}}, "required": ["project", "relative_path", "content"]}},
    {"name": "update_file", "description": "Update an existing AI-generated feature file.", "input_schema": {"type": "object", "properties": {"project": {"type": "string", "enum": ["frontend", "backend"]}, "relative_path": {"type": "string"}, "content": {"type": "string"}}, "required": ["project", "relative_path", "content"]}},
]


def _root(project):
    if project == "backend":
        return Path(settings.ROOT_DIR).resolve()
    if project == "frontend":
        return Path(getattr(settings, "AI_FRONTEND_PATH", Path(settings.ROOT_DIR).parent / "apt-utility-website")).resolve()
    raise ValueError("Invalid project.")


def _path(project, relative_path):
    root = _root(project)
    target = (root / relative_path).resolve()
    if not target.is_relative_to(root) or any(part in BLOCKED_PARTS or part == ".env" or part.startswith(".env.") for part in target.relative_to(root).parts):
        raise ValueError("Access to this path is not allowed.")
    return root, target


def _allowed(path):
    return path.name != ".env" and not path.name.startswith(".env.") and not any(part in BLOCKED_PARTS for part in path.parts)


def execute_code_tool(name, arguments):
    project = arguments.get("project")
    root, target = _path(project, arguments.get("relative_path", "."))
    if name == "list_files":
        if not target.is_dir(): raise ValueError("The requested path is not a directory.")
        return "\n".join(sorted(item.name + ("/" if item.is_dir() else "") for item in target.iterdir() if _allowed(item))[:MAX_LIST_ITEMS]) or "Directory is empty."
    if name in {"search_files", "search_content"}:
        query = arguments.get("query", "").strip().lower()
        if not query: raise ValueError("Search query cannot be empty.")
        matches = []
        for path in target.rglob("*") if target.is_dir() else []:
            if len(matches) >= MAX_SEARCH_RESULTS or not path.is_file() or not _allowed(path): continue
            if name == "search_files" and query in path.name.lower(): matches.append(str(path.relative_to(root)))
            elif name == "search_content" and path.suffix.lower() in TEXT_EXTENSIONS and path.stat().st_size <= MAX_FILE_SIZE:
                for number, line in enumerate(path.read_text(encoding="utf-8", errors="ignore").splitlines(), 1):
                    if query in line.lower():
                        matches.append(f"{path.relative_to(root)}: line {number}: {line.strip()[:MAX_SEARCH_SNIPPET_CHARS]}")
                        break
        return "\n".join(matches) or f"No matches found for '{query}'."
    if name == "read_file":
        if not target.is_file() or target.stat().st_size > MAX_FILE_SIZE: raise ValueError("File not found or too large.")
        return target.read_text(encoding="utf-8")[:MAX_FILE_CHARS]
    if name == "read_file_range":
        start, end = arguments["start_line"], arguments["end_line"]
        if not target.is_file() or start < 1 or end < start or end - start > 300: raise ValueError("Invalid file or line range.")
        return "\n".join(f"{n}: {line}" for n, line in enumerate(target.read_text(encoding="utf-8").splitlines()[start - 1:end], start))
    if name == "create_file":
        relative = target.relative_to(root).parts
        allowed_page = project == "frontend" and target.name == "page.tsx" and len(relative) >= 3 and relative[:2] == ("src", "app") and relative[2].startswith("ai_generated_")
        if not allowed_page and not target.name.startswith("ai_generated_"): raise ValueError("Only AI-generated feature files may be created.")
        if target.exists(): raise ValueError("File already exists.")
        target.parent.mkdir(parents=True, exist_ok=True); target.write_text(arguments["content"], encoding="utf-8"); return f"Created file: {target}"
    if name == "update_file":
        relative = target.relative_to(root).parts
        if not (len(relative) >= 3 and relative[0] == "src" and relative[1] in {"app", "components"} and relative[2].startswith("ai_generated_") and target.is_file()): raise ValueError("Only generated feature files may be modified.")
        target.write_text(arguments["content"], encoding="utf-8"); return f"Updated file: {target}"
    raise ValueError("Unknown CODE tool.")
