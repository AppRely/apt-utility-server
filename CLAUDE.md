# CLAUDE.md — `apt-utility-server`

This file provides architecture, flow diagrams, run commands, and engineering rules for developers and Claude working on `apt-utility-server`.

---

## 1. Overview

`apt-utility-server` is the **Django 5.2 + DRF** backend for APT video-tracking review, trajectory editing, and the integrated **Claude AI Assistant** (`src/ai_assistant/`).

- **Stack**: Python 3.11, Django 5.2, Django REST Framework 3.16, PostgreSQL 14.2, Redis.
- **Companion Frontend**: `../apt-utility-website` (Next.js 15 App Router on `http://localhost:3000`).
- **Core Modules (`src/`)**:
  - `src/config/` — Django settings (`common.py`, `local.py`, `production.py`).
  - `src/urls.py` — Root URL routing (`/api/v1/videos/`, `/api/v1/ai/`, `/swagger/`, `/health/`).
  - `src/video/` — Video/TRK persistence, streaming, analysis, and editing services (`LinkObjectService`, etc.).
  - `src/ai_assistant/` — AI Assistant (`agents/`, `claude/`, `context/`, `instructions/`, `tools/`, `write/`).

---

## 2. AI Assistant Flow Diagrams

All chat requests enter `POST /api/v1/ai/request/` and are classified by `RequestRouter` into **3 paths**: `CHAT`, `DATA`, or `CODE`.

```mermaid
flowchart TD
    U["User Prompt in Chat UI"] --> API["POST /api/v1/ai/request/"]
    API --> R["RequestRouter.route()"]
    R -->|"Simple greeting / general APT"| CHAT["CHAT: ChatAgent"]
    R -->|"Project counts / frames / link / interpolate"| DATA["DATA: DataAgent"]
    R -->|"New UI page / code question / file edit"| CODE["CODE: CodeAgent"]
```

### A. Simple Chat Flow (`CHAT`)
Example: `"hi"` or `"What is APT?"`

```mermaid
flowchart LR
    P["Prompt: 'hi' or 'What is APT?'"] --> F{"Greeting fast-path?"}
    F -->|"Yes"| FAST["Instant local reply (0 Claude tokens)"]
    F -->|"No"| CA["ChatAgent (no write tools)"] --> ANS["Direct text response"]
```

### B. Data Flow (`DATA`)
Examples:
- **Read:** `"How many objects are in project 9?"`
- **Write:** `"Link object 3 and object 7 in project 9"`

```mermaid
flowchart TD
    P["DATA Request"] --> DA["DataAgent"]
    DA -->|"Read query"| RT["Read-only data_tools"] --> ANS["Formatted answer"]
    DA -->|"Write intent (link / interpolate)"| PREV["Prepare preview + store in Redis (ConfirmationState) & DB (WriteExecution)"]
    PREV --> UI["UI shows Confirm / Cancel buttons"]
    UI -->|"Confirm: POST /api/v1/ai/write/confirm/"| EXEC["Atomic claim -> LinkObjectService / Interpolate -> PostgreSQL"]
    UI -->|"Cancel: POST /api/v1/ai/write/cancel/"| CANC["Mark CANCELLED (DB untouched)"]
```

### C. Code Flow (`CODE`)
Examples:
- **Create:** `"Create a new page to list projects with a Delete button"`
- **Modify:** `"can you change the color of bulk link button to light blue"`
- **Blocked:** `"Delete src/components/ai-assistant/AIAssistant.tsx"`

```mermaid
flowchart TD
    P["CODE Request"] --> DEL{"Asks to delete/wipe existing files?"}
    DEL -->|"Yes"| BLK["Immediate refusal (0 Claude calls)"]
    DEL -->|"No"| CLS{"classify_code_task()"}
    CLS -->|"CREATE"| CF["create_file -> src/app/ai_generated_<feature>/page.tsx"] --> LINK["Preview URL + AI Generated Pages sidebar"]
    CLS -->|"MODIFY"| PF["propose_file_update (target + replacement)"]
    PF --> PROT{"Protected path? (.env, write/, config/, migrations/)"}
    PROT -->|"Yes"| REJ["Rejected immediately"]
    PROT -->|"No"| STG["Stage diff + expected_sha256 in ConfirmationState"]
    STG --> UI["UI renders diff + Confirm Update / Cancel Update"]
    UI -->|"Confirm"| ATOM["Verify SHA-256 -> atomic write -> post-write verify"]
    UI -->|"Cancel"| UNTOUCHED["File left untouched"]
```

---

## 3. Examples & Screenshots

For full prompt/response examples and UI screenshots (`CHAT`, `DATA`, `CODE`, and guardrails), see the separate examples guide:

- **[AI Assistant Examples & Screenshots](docs/AI_ASSISTANT_EXAMPLES.md)**

---

## 4. How to Run (Steps & Commands)

Run from `apt-utility-server/`:

### Option A: Full Stack Launcher (Backend + Frontend)
```bash
# Start current branch (Backend :8002, Frontend :3000, Postgres :5432, Redis :6380)
./start-apt.sh --current-branch

# Stop both stacks safely (preserves db-data/)
./stop-apt.sh
```

### Option B: Backend Services Only (Docker Compose)
```bash
cp .env.dist .env
docker compose up --build -d
docker compose exec web python manage.py migrate
docker compose logs -f web
```

### Testing & Linting
```bash
# Run pytest inside the web container
docker compose exec web pytest src/ai_assistant/tests/test_code_guardrails_and_confirmation.py -v

# Run pre-commit checks (Ruff line-length=120, import sort, django-upgrade 5.2, secret scan)
docker compose exec web pre-commit run --files <file1> <file2>
```

### AI Settings Configuration
- Open `http://localhost:3000/ai-settings` (or use `POST /api/v1/ai/api-key/`) to set the Anthropic API key and Claude model.

---

## 5. Coding Conventions & AI Safety Rules

- **Thin views:** Keep DRF views (`views.py`) thin; validate in `serializers.py` and put business logic in `services/`.
- **Never delete existing codebase files:** Destructive delete requests are blocked in `CodeAgent`.
- **Generated features:** New AI-created features must use `ai_generated_<feature>/ai_generated_<name>` (and stay outside `migrations`, `management`, `tests`, `config`, and `ai_assistant`).
- **Confirmed edits:** Existing non-generated file edits must go through `propose_file_update` -> `ConfirmationState` + `WriteExecution` -> explicit user confirmation.
- **Protected paths:** `.env*`, `.git`, `migrations/`, `db-data/`, `src/ai_assistant/claude/configuration.py`, `src/ai_assistant/tools/code_tools.py`, and `src/ai_assistant/write/` cannot be modified by the AI assistant.
