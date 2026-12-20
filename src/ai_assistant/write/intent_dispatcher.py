import logging

from django.db import DatabaseError
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response

from src.ai_assistant.activity import record_activity

from .confirmation_state import ConfirmationState
from .intent_detection import is_gap_request, link_object_ids, requested_object_id
from .previews import _active_bounds, prepare_interpolation_preview, prepare_link_preview
from .response_formats import format_interpolation_preview

logger = logging.getLogger(__name__)


def _frontend_action(action):
    payload = action.get("payload") or {}
    result = {
        "action_id": action.get("confirmation_id"),
        "project_id": payload.get("project_id"),
        "action_kind": action.get("action_kind"),
    }
    for key in (
        "object_id",
        "object_ids",
        "object_1_id",
        "object_1_start",
        "object_1_end",
        "object_2_id",
        "object_2_start",
        "object_2_end",
        "gap_count",
        "gaps",
        "scope",
    ):
        if key in payload:
            result[key] = payload[key]
    return result


def dispatch_write_intent(*, message, project_id, request_id, conversation_id, usage):
    """Return a response for deterministic write intent, or None for normal routing."""
    parsed_link_object_ids = link_object_ids(message)
    if parsed_link_object_ids is not None:
        record_activity(stage="link_preview", message="Link preview started", status="running")
        if project_id is None:
            return Response(
                {
                    "success": False,
                    "agent": "DATA",
                    "response": "Please provide a project ID before requesting a link.",
                    "request_id": request_id,
                    "execution_log": [],
                    "usage": usage(),
                    "conversation_id": conversation_id,
                }
            )
        object_1_id, object_2_id = parsed_link_object_ids
        try:
            object_1_start, object_1_end = _active_bounds(project_id, object_1_id)
            object_2_start, object_2_end = _active_bounds(project_id, object_2_id)
            preview = prepare_link_preview(
                project_id=project_id,
                payload={
                    "operation": "link",
                    "object_1_id": object_1_id,
                    "object_1_start": object_1_start,
                    "object_1_end": object_1_end,
                    "object_2_id": object_2_id,
                    "object_2_start": object_2_start,
                    "object_2_end": object_2_end,
                },
            )
            action = ConfirmationState().create(preview)
        except ValidationError as error:
            return Response(
                {
                    "success": False,
                    "agent": "DATA",
                    "response": f"The link cannot be prepared: {error.detail}",
                    "request_id": request_id,
                    "execution_log": [],
                    "usage": usage(),
                    "conversation_id": conversation_id,
                },
                status=400,
            )
        except DatabaseError:
            logger.exception("Link preview database failure | request_id=%s", request_id)
            return Response(
                {
                    "success": False,
                    "agent": "DATA",
                    "response": "Link preview is temporarily unavailable.",
                    "request_id": request_id,
                    "execution_log": [],
                    "usage": usage(),
                    "conversation_id": conversation_id,
                },
                status=503,
            )
        except Exception:
            logger.exception("Link preview failed | request_id=%s", request_id)
            return Response(
                {
                    "success": False,
                    "agent": "DATA",
                    "response": "The link could not be prepared safely.",
                    "request_id": request_id,
                    "execution_log": [],
                    "usage": usage(),
                    "conversation_id": conversation_id,
                },
                status=400,
            )
        logger.info(
            "Link preview confirmation created | request_id=%s | project_id=%s | confirmation_id=%s",
            request_id,
            project_id,
            action.get("confirmation_id"),
        )
        record_activity(stage="link_preview", message="Link preview completed", status="completed")
        return Response(
            {
                "success": True,
                "agent": "DATA",
                "response": (
                    f"Link preview ready for Object ID {object_1_id} and Object ID "
                    f"{object_2_id} in Project {project_id}.\n\n"
                    f"- Object {object_1_id}: frames {object_1_start}–{object_1_end}\n"
                    f"- Object {object_2_id}: frames {object_2_start}–{object_2_end}\n\n"
                    "Linking these trajectories will modify project data and create an "
                    "undoable backend operation. Do you want to continue?"
                ),
                "action_type": "confirmation_required",
                "action": _frontend_action(action),
                "request_id": request_id,
                "execution_log": [{"step": "Link preview", "status": "completed", "agent": "DATA"}],
                "usage": usage(),
                "conversation_id": conversation_id,
            }
        )

    if not is_gap_request(message):
        return None
    record_activity(stage="interpolation_preview", message="Interpolation preview started", status="running")
    if project_id is None:
        return Response(
            {
                "success": False,
                "agent": "DATA",
                "response": "Please provide a project ID before requesting interpolation.",
                "request_id": request_id,
                "execution_log": [],
                "usage": usage(),
                "conversation_id": conversation_id,
            }
        )
    object_id = requested_object_id(message)
    try:
        preview = prepare_interpolation_preview(
            project_id=project_id, object_ids=[object_id] if object_id is not None else None
        )
        preview["scope"] = (
            f"Object ID {object_id} in Project {project_id}"
            if object_id is not None
            else f"all objects in Project {project_id}"
        )
    except ValidationError as error:
        return Response(
            {
                "success": False,
                "agent": "DATA",
                "response": f"Interpolation cannot be prepared: {error.detail}",
                "request_id": request_id,
                "execution_log": [],
                "usage": usage(),
                "conversation_id": conversation_id,
            },
            status=400,
        )
    except DatabaseError:
        logger.exception("Interpolation preview database failure | request_id=%s", request_id)
        return Response(
            {
                "success": False,
                "agent": "DATA",
                "response": "Interpolation preview is temporarily unavailable.",
                "request_id": request_id,
                "execution_log": [],
                "usage": usage(),
                "conversation_id": conversation_id,
            },
            status=503,
        )
    if not preview["gap_count"]:
        return Response(
            {
                "success": True,
                "agent": "DATA",
                "response": f"Object {object_id} in project {project_id} has no missing gaps to interpolate.",
                "action_type": None,
                "request_id": request_id,
                "execution_log": [{"step": "Interpolation preview", "status": "completed", "agent": "DATA"}],
                "usage": usage(),
                "conversation_id": conversation_id,
            }
        )
    action = ConfirmationState().create(preview)
    return Response(
        {
            "success": True,
            "agent": "DATA",
            "response": format_interpolation_preview(preview),
            "action_type": "confirmation_required",
            "action": _frontend_action(action),
            "request_id": request_id,
            "execution_log": [{"step": "Interpolation preview", "status": "completed", "agent": "DATA"}],
            "usage": usage(),
            "conversation_id": conversation_id,
        }
    )
