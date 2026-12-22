# CLAUDE.md — `apt-utility-server`

This file provides guidance for Claude and developers working on `apt-utility-server`.

## 1. Architecture Overview
- **Stack**: Python 3.11, Django 5.2, Django REST Framework, PostgreSQL 14.2, Redis.
- **Companion Frontend**: `../apt-utility-website` (Next.js 15 App Router on `:3000`).
- **Layout (`src/`)**:
  - `src/config/` — Django settings (`common.py`, `local.py`, `production.py`).
  - `src/urls.py` — Root URL routing (`/api/v1/videos/`, `/api/v1/ai/`, etc.).
  - `src/video/` — Core APT video & trajectory domain (`models.py`, `serializers.py`, `views.py`, `services/`).
  - `src/ai_assistant/` — Migrated Claude AI Assistant (`agents/`, `claude/`, `context/`, `instructions/`, `tools/`, `write/`).
  - `src/users/`, `src/files/`, `src/notifications/`, `src/social/`, `src/common/`.

## 2. Local Docker & Testing Commands
Run from `apt-utility-server/`:
- **Start stack**: `docker compose up --build` (exposes backend on `http://localhost:8002`, Postgres on `5432`, Redis on `6380`).
- **Run tests**: `docker compose exec web pytest <path> -v`
- **Run pre-commit checks**: `docker compose exec web pre-commit run --files <file1> <file2>`
  *(Note: `.pre-commit-config.yaml` enforces Ruff `line-length=120`, import sorting, `django-upgrade --target-version 5.2`, and private-key checks.)*

## 3. Coding Conventions
- Keep DRF views (`views.py`) thin: validate via `serializers.py` and delegate business logic to `services/`.
- Reuse existing helpers/services instead of duplicating logic; keep functions focused and shallow.
- Never commit `.env`, secrets, or API keys.

## 4. AI Assistant Safety Rules
- **Never delete existing codebase files.**
- New AI-generated modules use `ai_generated_<feature>/ai_generated_<name>` (and must stay outside `migrations`, `management`, `tests`, `config`, and `ai_assistant`).
- Existing non-generated codebase updates must go through `propose_file_update` → `ConfirmationState` + `WriteExecution` → explicit user confirmation (`/api/v1/ai/write/confirm/`).
- Protected paths (`.env*`, `.git`, `migrations/`, `db-data/`, `src/ai_assistant/claude/configuration.py`, `src/ai_assistant/tools/code_tools.py`, `src/ai_assistant/write/`) must never be modified by the AI assistant.
