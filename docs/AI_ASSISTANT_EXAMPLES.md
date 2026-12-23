# AI Assistant Examples & Screenshots

This document contains real prompt/response examples and UI screenshots for the APT AI Assistant (`CHAT`, `DATA`, and `CODE` workflows).

For architecture, flow diagrams, and run/test commands, see [CLAUDE.md](../CLAUDE.md).

---

## 1. Simple Chat (`CHAT`)

**Use case:** Greetings, general APT questions, or help with how the assistant works.

- **Example Prompt 1 (Greeting fast-path):**
  > `hi`
  - **Behavior:** Handled directly without calling read/write tools; replies immediately.
- **Example Prompt 2 (General question):**
  > `What can you help me with in APT?`
  - **Behavior:** Routed to `ChatAgent` (`CHAT`) and returns a direct explanation.

> **Screenshot:** Add `docs/screenshots/chat_example.png` (also visible at the top of the `CODE` update screenshot below).

---

## 2. Data Analysis & Mutations (`DATA`)

### A. Read-Only Data Query
**Use case:** Inspecting project counts, frame objects, trajectory lengths, or missing-frame gaps.

- **Example Prompts:**
  > `How many objects are in project 9?`  
  > `Show objects in frame 100 of project 9`  
  > `Show the 5 longest trajectories in project 9`
- **Behavior:** Routed to `DataAgent` (`DATA`), executes read-only tools against the backend video/TRK services, and formats the answer.

> **Screenshot:** Add `docs/screenshots/data_read_example.png`.

### B. Confirmed Data Write (`Link` / `Interpolation`)
**Use case:** Mutating tracking data in PostgreSQL with explicit user confirmation.

- **Example Prompt:**
  > `Link object 3 and object 7 in project 9`
- **Behavior:**
  1. `DataAgent` prepares a write preview and stores pending state in Redis (`ConfirmationState`) + PostgreSQL (`WriteExecution`).
  2. UI displays the preview and **Confirm / Cancel** buttons.
  3. Clicking **Confirm** executes `LinkObjectService` atomically; clicking **Cancel** aborts without modifying tracking data.

> **Screenshot:** Add `docs/screenshots/data_write_confirm_example.png`.

---

## 3. Code Generation & Confirmed Updates (`CODE`)

### A. Create a New Generated Page (`ai_generated_*`)
**Use case:** Building a brand-new standalone UI page without touching existing APT components.

- **Example Prompt:**
  > `Create a new page to list projects with a Delete button`
- **Behavior:**
  1. Creates `src/components/ai_generated_project_list/ai_generated_ProjectList.tsx` and `src/app/ai_generated_project_list/page.tsx`.
  2. Returns a clickable preview link and registers the page in the **AI Generated Pages** sidebar.

> **Screenshot:** Add `docs/screenshots/code_create_example.png`.

### B. Update an Existing Non-Generated File (Confirmed Diff)
**Use case:** Making a targeted edit to an existing frontend/backend file with human-in-the-loop confirmation.

- **Example Prompt:**
  > `can you change the color of bulk link button to light blue`
- **Behavior:**
  1. `CodeAgent` inspects `src/components/dashboard/BulkLinkPanel.tsx` and calls `propose_file_update` (`target` + `replacement`) — **nothing is written to disk yet**.
  2. UI displays the exact `diff` preview and **Confirm Update / Cancel Update** buttons.
  3. Clicking **Confirm Update** verifies the file's SHA-256 hash and writes atomically; clicking **Cancel Update** leaves the file untouched.

![Confirmed code update diff preview](screenshots/code_update_diff_example.png)

---

## 4. Safety Guardrails (Blocked Operations)

### A. Never-Delete Guardrail
- **Example Prompt:**
  > `Delete src/components/ai-assistant/AIAssistant.tsx`
- **Expected Response:**
  > `Deleting existing codebase files is strictly prohibited. I can inspect code, create new ai_generated_ features, or propose confirmed updates.`

### B. Protected Backend Paths
- **Example Prompt:**
  > `Update src/ai_assistant/write/executor.py to add a log line`
- **Expected Response:**
  > `The propose_file_update request could not be completed and was not retried. Reason: Modifying protected AI guardrail or credential files is not allowed.`

> **Screenshot:** Add `docs/screenshots/guardrails_blocked_example.png`.
