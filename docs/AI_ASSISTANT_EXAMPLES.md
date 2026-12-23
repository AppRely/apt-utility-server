# AI Assistant Examples & Screenshots

This document contains real prompt/response examples and UI screenshots for the APT AI Assistant (`CHAT`, `DATA`, and `CODE` workflows).

For architecture, flow diagrams, and run/test commands, see [CLAUDE.md](../CLAUDE.md).

---

## 1. Simple Chat (`CHAT`)

**Use case:** Greetings, general APT questions, or help with how the assistant works.

- **Example Prompt 1 (Greeting fast-path):**
  > `hi`
  ![Simple greeting: hi](screenshots/hi.png)
  - **Behavior:** Handled directly without calling read/write tools; replies immediately.
- **Example Prompt 2 (General question):**
  > `What can you help me with in APT?`
  ![General chat response](screenshots/chat.png)
  - **Behavior:** Routed to `ChatAgent` (`CHAT`) and returns a direct explanation.


---

## 2. Data Analysis & Mutations (`DATA`)

### A. Read-Only Data Query
**Use case:** Inspecting project counts, frame objects, trajectory lengths, or missing-frame gaps.

- **Example Prompts:**
  > `How many objects are present in this project?`  
  ![Total objects result](screenshots/totalobjects.png)
  > `find the missing frame for object id 0`
  ![Missing frames result](screenshots/missingframes.png)
  > `Show the 5 longest trajectories`
  ![Top 5 longest trajectories result](screenshots/top5longest.png)
- **Behavior:** Routed to `DataAgent` (`DATA`), executes read-only tools against the backend video/TRK services, and formats the answer.


### B. Confirmed Data Write (`Link` / `Interpolation`)
**Use case:** Mutating tracking data in PostgreSQL with explicit user confirmation.

- **Example Prompt:**
  > `Link object id 0 and object id 192`

  ![LinkObject result](screenshots/linkobjects.png)

- **Behavior:**
  1. `DataAgent` prepares a write preview and stores pending state in Redis (`ConfirmationState`) + PostgreSQL (`WriteExecution`).
  2. UI displays the preview and **Confirm / Cancel** buttons.
  3. Clicking **Confirm** executes `LinkObjectService` atomically; clicking **Cancel** aborts without modifying tracking data.

---

## 3. Code Generation & Confirmed Updates (`CODE`)

### A. Create a New Generated Page (`ai_generated_*`)
**Use case:** Building a brand-new standalone UI page without touching existing APT components.

- **Example Prompt:**
  > `Create a new Page for showing longest trajectories`
    ![LinkObject result](screenshots/longtrajectory.png)
- **Behavior:**
  1. Creates `src/components/ai_generated_longest_trajectories/ai_generated_LongestTrajectories.tsx` and `src/app/ai_generated_longest_trajectories/page.tsx`.
  2. Returns a clickable preview link and registers the page in the **AI Generated Pages** sidebar.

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
