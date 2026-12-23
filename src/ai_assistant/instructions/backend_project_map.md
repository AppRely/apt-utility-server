# APT backend project map (`apt-utility-server`)

## Structure

- Django 5.2 + Django REST Framework + PostgreSQL + Redis.
- Root settings & URLs: `src/config/` (`common.py`, `local.py`, `production.py`), `src/urls.py`, `src/wsgi.py`.
- Domain apps under `src/`:
  - `src/video/` — core project, frame, object trajectory, confusion, and audit APIs (`models.py`, `serializers.py`, `views.py`, `services/`).
  - `src/ai_assistant/` — Claude AI assistant (`agents/`, `claude/`, `context/`, `instructions/`, `tools/`, `write/`, `models.py`, `views.py`, `urls.py`).
  - `src/users/` — custom `users.User` model, auth, and test factories.
  - `src/files/`, `src/notifications/`, `src/social/`, `src/common/` — supporting modules.

## Core `src/video/` Models & Services

- Models (`src/video/models.py`): `Project` (`project_id` PK), `VideoFrame`, `FrameObject`, `ObjectTrack`, `ActivityLog`.
- Services (`src/video/services/`):
  - `ObjectLifecycleService` — active object bounds and tracks.
  - `LinkObjectService` — `link`, `overlap`, and `bulk_link` execution.
  - `BreakObjectService` — split trajectory `after` or `before` a `break_frame`.
  - `TrajectoryGapService`, `ProjectTrajectoryGapService` — object & project-wide missing-frame gap detection.
  - `TrajectoryInterpolationService` — `interpolate_all` missing-frame gap filling.
  - `UndoRedoService` — project-level undo/redo.

## Key API Routes

- Video & Trajectory (`/api/v1/videos/` via `VideoViewSet` in `src/video/views.py`):
  - `GET /api/v1/videos/project-list/`
  - `GET /api/v1/videos/{project_id}/unique-ids/` & `.../unique-ids/{object_id}/?frame=NUM`
  - `GET /api/v1/videos/frame/` & `GET /api/v1/videos/{project_id}/frame-object-range/`
  - `GET /api/v1/videos/{project_id}/trajectory-gaps/` & `.../trajectory-gaps/project/`
  - `GET /api/v1/videos/{project_id}/trajectory-lengths/`
  - `POST /api/v1/videos/{project_id}/trajectory-clip-suggestions/`
  - `PUT /api/v1/videos/{project_id}/link-objects/`, `PUT .../swap-objects/`
  - `POST /api/v1/videos/{project_id}/objects/break/`, `POST .../clip-object/`, `POST .../objects/delete/`
  - `POST /api/v1/videos/{project_id}/interpolate-all-trajectories/`
  - `POST /api/v1/videos/undo/`, `POST /api/v1/videos/redo/`
  - `GET /api/v1/videos/activity/logs/?video_id=ID`
- AI Assistant (`/api/v1/ai/` in `src/ai_assistant/urls.py`):
  - `GET status/`, `POST request/`, `POST write/confirm/`, `POST write/cancel/`, `POST link/select/`
  - `GET api-key/status/`, `GET/POST/DELETE api-key/`, `GET models/`, `POST models/discover/`

## Generation & Modification Guidance

- Never delete existing codebase files.
- New backend helper modules must use `src/<app>/ai_generated_<feature>/ai_generated_<name>.py` outside `migrations`, `management`, `templatetags`, `tests`, `config`, and `ai_assistant`.
- Any edit to an existing non-generated backend file must use `propose_file_update` so the user reviews the diff and confirms before writing.
