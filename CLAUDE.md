# CLAUDE.md — `apt-utility-server`

This file provides architecture, flow diagrams, run commands, and engineering rules for developers and Claude working on `apt-utility-server`.

---

## How to Run

1. Pull the latest `beta` branch in both repositories:

   - `apt-utility-server`
   - `apt-utility-website`

2. In `apt-utility-server/.env`, add or update:

   ```env
   AI_ENABLED=true
   AI_DATA_AGENT_ENABLED=true
   AI_CODE_AGENT_ENABLED=true
   BROKER_URL=redis://redis:6379
   AI_FRONTEND_PATH=/workspace/apt-utility-website
   ```

   The frontend `.env` should contain the browser-reachable backend URL:

   ```env
   NEXT_PUBLIC_SERVER_ENDPOINT=http://localhost:8002
   ```

3. Build and start the Docker services:

   ```bash
   docker compose up --build
   ```

   If Docker reports an orphan container or a stale service, remove the reported orphan container and run the build command again.

4. After the backend and frontend are running, open APT and go to the AI Settings page.

5. Configure the Anthropic API key and Claude model. After saving the configuration, the chatbot is ready to use.

6. If any error occurs during setup or while using the chatbot, record the error message and logs and report it so it can be investigated.

Example first request:

```text
User: How many objects are in project 30?
Assistant: The DATA Agent checks the project and returns the object count.
```

---

## AI Assistant Technical Reference

### 1. Overview

The AI Assistant provides conversational help, project-data analysis, trajectory write operations, generated pages, and confirmed code updates. Requests enter the AI API, are classified by the router, and are handled by the CHAT, DATA, or CODE agent. Redis stores short-lived conversation and confirmation state; PostgreSQL stores durable conversations, messages, and write execution records.

### 2. Technology Stack

- **Claude API / Anthropic SDK** — routing, chat, data analysis, and code-agent reasoning.
- **Django + Django REST Framework** — API views, serializers, models, and permissions.
- **Redis** — conversation context, pending actions, and confirmation state with TTLs.
- **PostgreSQL** — projects, conversation history, and durable write execution records.
- **Python libraries** — `redis`, `anthropic`, `difflib`, `hashlib`, and Django services/utilities.

### 3. Folder Structure

```text
src/ai_assistant/
├── agents/          # Request router and CHAT, DATA, and CODE agents
├── claude/          # Claude client, credentials, model discovery, token tracking
├── context/         # Project-context validation and request context helpers
├── instructions/    # Agent prompts and frontend/backend project maps
├── tools/           # DATA tools and guarded CODE tools
├── write/           # Previews, confirmation state, cancellation, execution
├── models.py        # Conversations, messages, provider config, write executions
├── serializers.py   # Request and conversation validation
├── urls.py          # AI endpoint routing
└── views.py         # API endpoints and request orchestration
```

Important entry points are `views.py`, `agents/router.py`, `agents/chat_agent.py`, `agents/data_agent.py`, `agents/code_agent.py`, `tools/code_tools.py`, `write/confirmation_state.py`, and `write/executor.py`.

### 4. Environment Variables

| Variable | Required | Default / purpose |
| --- | --- | --- |
| `AI_ENABLED` | Yes for AI | `False`; enables the assistant |
| `AI_DATA_AGENT_ENABLED` | Optional | `False`; enables DATA operations |
| `AI_CODE_AGENT_ENABLED` | Optional | `False`; enables CODE operations |
| `ANTHROPIC_API_KEY` | Optional | Can be configured later in AI Settings |
| `CLAUDE_MODEL` | Optional | `claude-sonnet-4-5` unless configured in AI Settings |
| `AI_MAX_TOKENS` | Optional | `2048` |
| `AI_CODE_MAX_TOKENS` | Optional | `8192` |
| `AI_ROUTER_MAX_TOKENS` | Optional | `120` |
| `AI_CLAUDE_TIMEOUT` | Optional | `60` seconds |
| `AI_CONFIRMATION_TTL` | Optional | `300` seconds |
| `AI_EXECUTION_STATE_TTL` | Optional | `86400` seconds |
| `BROKER_URL` | Required | Redis URL, normally `redis://redis:6379` |
| `AI_FRONTEND_PATH` | Required for CODE | Frontend path visible to the CODE agent |
| `NEXT_PUBLIC_SERVER_ENDPOINT` | Frontend | Browser-reachable backend URL |

Backend AI settings are read in `src/config/common.py`. The frontend reads `NEXT_PUBLIC_SERVER_ENDPOINT` at build/runtime configuration time. API keys and models may be configured through the AI Settings UI instead of being placed in `.env`.

### 5. Initial Setup

1. Pull the `beta` branch in both `apt-utility-server` and `apt-utility-website`.
2. Copy `apt-utility-server/.env.dist` to `.env` if needed.
3. Add the AI flags, Redis URL, and frontend path to the backend `.env`:

   ```env
   AI_ENABLED=true
   AI_DATA_AGENT_ENABLED=true
   AI_CODE_AGENT_ENABLED=true
   BROKER_URL=redis://redis:6379
   AI_FRONTEND_PATH=/workspace/apt-utility-website
   ```

4. Set `NEXT_PUBLIC_SERVER_ENDPOINT=http://localhost:8002` in the frontend `.env`.
5. Start the stack:

   ```bash
   docker compose up --build
   ```

6. Run migrations if the stack does not run them automatically:

   ```bash
   docker compose exec web python manage.py migrate
   ```

7. Open APT, configure the Anthropic API key and model in AI Settings, and send a test request. If Docker reports orphan containers, remove the reported orphan and rebuild. Save the error message and service logs when reporting a failure.

### 6. Claude API Configuration

`ClaudeClient` creates Anthropic requests using the active API key, model, timeout, and token limits. The API key can come from environment configuration or the AI Settings endpoints. The configuration helpers validate keys, mask them in responses, persist managed configuration, and support model discovery. Keep `AI_CREDENTIAL_ENCRYPTION_KEY` stable when encrypted credential storage is enabled.

### 7. Request Lifecycle

1. The frontend posts `message`, optional `project_id` and `conversation_id`, and the browser `client_id` to `POST /api/v1/ai/request/`.
2. `AiRequestSerializer` validates the payload in `views.py`.
3. The backend verifies the conversation belongs to the supplied client and loads Redis context through `ConversationState`.
4. The user message is stored as a `ConversationMessage`.
5. `dispatch_write_intent()` handles supported deterministic link/interpolation intents first.
6. If no deterministic intent matches, `RequestRouter.route()` classifies the request.
7. The selected agent calls Claude and/or registered Python tools.
8. The assistant response, recent history, pending context, and activity information are updated.
9. `request_assistant()` returns an SSE stream with `activity`, `final`, or `error` events.
10. The frontend consumes the stream, renders the final answer, and stores the returned conversation ID.

### 8. Agent Architecture

#### CHAT Agent

`agents/chat_agent.py` handles general questions and uses recent conversation messages. Exact greetings use a local fast path and do not consume Claude tokens. CHAT has no write tools.


#### DATA Agent

`agents/data_agent.py` answers project, frame, object, and trajectory questions using registered read/data tools. It receives project context, conversation history, and pending data context. Link and interpolation requests are converted into previews rather than being executed immediately.

#### CODE Agent

`agents/code_agent.py` explores the configured frontend/backend codebase. CREATE tasks write only approved `ai_generated_` files. MODIFY tasks use guarded reads and `propose_file_update` for existing files. Delete requests, protected paths, symlinks, empty content, oversized content, and unsafe locations are rejected.

### 9. Session Management

The frontend creates a browser `client_id` and stores it in `localStorage`, along with the selected `conversation_id`. PostgreSQL stores durable `Conversation` and `ConversationMessage` records. Redis stores short-lived working state under `ai:conversation:<id>`:

- `history`: the latest six user/assistant messages used as AI context.
- `pending_data`: temporary context for a multi-step DATA interaction.
- `pending_link`: pending action information.

Redis conversation state has a 30-minute TTL and is rebuilt from the latest database messages when it expires. Redis expiry does not delete the durable conversation history. The client ID is a browser identifier, not strong authentication; production deployments should associate conversations with authenticated users.

### 10. Write Operations

- **Link/interpolation:** intent dispatch creates a preview and stores confirmation state; the UI asks the user to confirm or cancel.
- **Confirmation:** the endpoint claims the action once, validates the project, calls the relevant APT service, and records the result in `WriteExecution`.
- **Cancellation:** marks the pending operation cancelled and does not mutate project data.
- **Code update:** `propose_file_update` builds a bounded diff and records the original SHA-256 without writing. Confirmation rechecks the hash, writes through a temporary file with an atomic replace, preserves permissions, and verifies the final file.
- **Stale preview:** if the target changed after preview, execution fails safely and requires a new proposal.

### 11. API Endpoint Reference

| Method | Endpoint | Purpose |
| --- | --- | --- |
| GET | `/api/v1/ai/status/` | AI feature status |
| GET | `/api/v1/ai/api-key/status/` | API key configuration status |
| POST | `/api/v1/ai/api-key/` | Save and validate API key configuration |
| DELETE | `/api/v1/ai/api-key/` | Remove API key configuration |
| GET | `/api/v1/ai/models/` | List configured/available models |
| POST | `/api/v1/ai/models/discover/` | Discover models using a configured key |
| POST | `/api/v1/ai/request/` | Submit a chatbot request as an SSE stream |
| GET/POST | `/api/v1/ai/conversations/` | List or create conversations |
| GET/PATCH/DELETE | `/api/v1/ai/conversations/<id>/` | Read, rename, or delete a conversation |
| POST | `/api/v1/ai/write/confirm/` | Confirm a pending write |
| POST | `/api/v1/ai/write/cancel/` | Cancel a pending write |
| POST | `/api/v1/ai/link/select/` | Select a candidate for a link operation |

---

<!-- Detailed request, agent, and write flows are documented in the Technical Reference above. -->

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

## Troubleshooting

| Problem | First checks |
| --- | --- |
| Claude is not connected | Configure and validate the API key and model in AI Settings. |
| AI Assistant is disabled | Check `AI_ENABLED`, `AI_DATA_AGENT_ENABLED`, and `AI_CODE_AGENT_ENABLED`. |
| Redis connection error | Check `BROKER_URL` and the Redis container. |
| DATA Agent gives incorrect results | Check router classification, tool parameters, and the called APT service. |
| Confirmation does not work | Check Redis pending state, confirmation TTL, and `WriteExecution` logs. |
| CODE Agent cannot find files | Check `AI_FRONTEND_PATH`, backend path configuration, and allowed paths. |
| Generated page does not appear | Check the generated-page frontend integration and the returned preview URL. |
| Claude times out | Check `AI_CLAUDE_TIMEOUT`, Claude logs, network access, and token limits. |

---

## Examples & Screenshots

For full prompt/response examples and UI screenshots (`CHAT`, `DATA`, `CODE`, and guardrails), see the separate examples guide:

- **[AI Assistant Examples & Screenshots](docs/AI_ASSISTANT_EXAMPLES.md)**


---

## Additional Development Commands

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

### AI Settings Configuration
- Open `http://localhost:3000/ai-settings` to set the Anthropic API key and Claude model after startup.

---
