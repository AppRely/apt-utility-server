import logging

from django.db import DatabaseError
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response

from src.ai_assistant.activity import record_activity

from .confirmation_state import ConfirmationState
from .frontend_actions import frontend_action
from .intent_detection import (
    is_gap_request,
    link_object_ids,
    object_operation,
    quick_action_without_ids,
    requested_object_id,
)
from .object_tools import break_object, clip_object, delete_object, swap_object
from .previews import _active_bounds, prepare_interpolation_preview, prepare_link_preview
from .response_formats import format_interpolation_preview

logger = logging.getLogger(__name__)


def dispatch_write_intent(*, message, project_id, request_id, conversation_id, usage):
    """Return a response for deterministic write intent, or None for normal routing."""
    quick_action = quick_action_without_ids(message)
    if quick_action:
        questions = {
            "missing_frames": "Choose how you want to find missing frames:",
            "link_objects": "Which two object IDs would you like to link?",
            "trajectory_overview": "Would you like an overview of all trajectories or a specific object ID?",
            "link_candidates": "Which object ID should I use to find linking candidates?",
            "swap": (
                "Please provide the two object IDs and the frame for the swap. "
                "Example: Swap object IDs 5 and 775 at frame 100."
            ),
            "break": "Please provide the object ID, break frame, and whether to break before or after that frame.",
            "delete": (
                "Please provide the object ID. I can delete its full active trajectory, "
                "or you can provide a frame range."
            ),
            "clip": "Please provide the object ID and frame range. Example: Clip object ID 5 from frame 0 to 150.",
        }
        return Response(
            {
                "success": True,
                "agent": "DATA",
                "response": questions[quick_action],
                "action_type": "quick_action_follow_up",
                "quick_action": quick_action,
                "request_id": request_id,
                "execution_log": [{"step": "Quick action", "status": "completed", "agent": "DATA"}],
                "usage": usage(),
                "conversation_id": conversation_id,
            }
        )
    parsed_object_operation = object_operation(message)
    if parsed_object_operation:
        operation, args = parsed_object_operation
        if project_id is None:
            return Response(
                {
                    "success": False,
                    "response": "Please provide a project ID.",
                    "request_id": request_id,
                    "usage": usage(),
                    "conversation_id": conversation_id,
                },
                status=400,
            )
        try:
            if operation == "delete" and "start_frame" not in args:
                args["start_frame"], args["end_frame"] = _active_bounds(project_id, args["object_id"])
            result = {"swap": swap_object, "break": break_object, "delete": delete_object, "clip": clip_object}[
                operation
            ](project_id=project_id, **args)
            return Response(
                {
                    "success": True,
                    "agent": "DATA",
                    "response": f"{operation.capitalize()} completed successfully.",
                    "action_type": f"{operation}_result",
                    "result": result,
                    "request_id": request_id,
                    "execution_log": [{"step": operation, "status": "completed", "agent": "DATA"}],
                    "usage": usage(),
                    "conversation_id": conversation_id,
                }
            )
        except (ValidationError, ValueError, TypeError) as error:
            return Response(
                {
                    "success": False,
                    "agent": "DATA",
                    "response": f"The {operation} could not be completed: {error}",
                    "request_id": request_id,
                    "usage": usage(),
                    "conversation_id": conversation_id,
                },
                status=400,
            )

    parsed_link_object_ids = link_object_ids(message)
    if parsed_link_object_ids is not None:
        record_activity(stage="link_preview", message="Link preview started", status="running")
        if project_id is None:
            record_activity(stage="link_preview", message="Link preview failed", status="failed")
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
                "action": frontend_action(action),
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
        record_activity(stage="interpolation_preview", message="Interpolation preview failed", status="failed")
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
            "action": frontend_action(action),
            "request_id": request_id,
            "execution_log": [{"step": "Interpolation preview", "status": "completed", "agent": "DATA"}],
            "usage": usage(),
            "conversation_id": conversation_id,
        }
    )
