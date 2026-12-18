import logging
import re

from django.conf import settings
from drf_yasg.utils import swagger_auto_schema
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response

from .agents.router import RequestRouter
from .claude.token_tracking import get_usage, reset_usage, start_usage_tracking
from .serializers import AiRequestSerializer
from .serializers import ApiKeyConfigurationSerializer, ApiKeyModelsSerializer
from .claude.configuration import AiCredentialError, get_configuration, get_configured_key_and_model, invalidate_model_cache, list_models, remove_configuration, save_configuration, validate_key
from .write.executor import cancel_confirmed, execute_confirmed
from .write.candidate_selection import CandidateSelectionState
from .write.confirmation_state import ConfirmationState
from .write.previews import prepare_interpolation_preview, prepare_link_preview
from rest_framework.exceptions import ValidationError
from .conversation_state import ConversationState
from uuid import uuid4

logger = logging.getLogger(__name__)


def _frontend_action(action):
    """Translate the durable confirmation record to the POC/frontend shape."""
    if not action:
        return None
    payload = action.get("payload") or {}
    result = {
        "action_id": action.get("confirmation_id"),
        "project_id": payload.get("project_id"),
        "action_kind": action.get("action_kind"),
    }
    for key in (
        "object_id", "object_ids", "object_1_id", "object_1_start", "object_1_end",
        "object_2_id", "object_2_start", "object_2_end", "gap_count", "gaps", "scope",
    ):
        if key in payload:
            result[key] = payload[key]
    return result


def _response_text(payload):
    return payload.get("response") or payload.get("message")


def _is_interpolation_request(message):
    lowered = message.lower()
    if re.search(r"\b(?:do not|don't|dont)\b", lowered):
        return False
    return bool(re.search(r"\b(?:fill|interpolate|repair)\b.*\b(?:missing|gap|gaps)\b", lowered))


def _is_gap_request(message):
    lowered = message.lower()
    return bool(
        re.search(r"\bmissing\s+(?:frames?|gaps?)\b", lowered)
        or re.search(r"\b(?:fill|interpolate|repair)\b.*\b(?:missing|gap|gaps)\b", lowered)
    )


def _requested_object_id(message):
    match = re.search(r"\bobject\s*(?:id)?\s*[:#=]?\s*(\d+)\b", message, re.IGNORECASE)
    return int(match.group(1)) if match else None


def _preview_gap_records(preview):
    records = []
    for item in preview.get("gaps", []):
        nested = item.get("gaps") if isinstance(item, dict) else None
        if isinstance(nested, list):
            records.extend(nested)
        else:
            records.append(item)
    return records


@api_view(["GET"])
@permission_classes([AllowAny])
def status(request):
    return Response(
        {
            "success": True,
            "app": "ai_assistant",
            "enabled": settings.AI_ENABLED,
            "data_agent_enabled": settings.AI_DATA_AGENT_ENABLED,
            "code_agent_enabled": settings.AI_CODE_AGENT_ENABLED,
        }
    )


@swagger_auto_schema(method="post", request_body=AiRequestSerializer)
@api_view(["POST"])
@permission_classes([AllowAny])
def request_assistant(request):
    serializer = AiRequestSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)

    if not settings.AI_ENABLED:
        return Response(
            {
                "success": False,
                "agent": None,
                "response": "AI Assistant is disabled.",
                "request_id": None,
                "execution_log": [],
                "usage": None,
            }
        )

    usage_token = start_usage_tracking()
    try:
        request_id = str(uuid4())
        logger.info(
            "AI request received | request_id=%s | project_id=%s",
            request_id, serializer.validated_data.get("project_id"),
        )
        conversation_id, conversation = ConversationState().get_or_create(
            serializer.validated_data.get("conversation_id")
        )
        message = serializer.validated_data["message"]
        project_id = serializer.validated_data.get("project_id")
        if _is_gap_request(message):
            if project_id is None:
                return Response({
                    "success": False,
                    "agent": "DATA",
                    "response": "Please provide a project ID before requesting interpolation.",
                    "request_id": request_id,
                    "execution_log": [],
                    "usage": get_usage(),
                    "conversation_id": conversation_id,
                })
            object_id = _requested_object_id(message)
            preview = prepare_interpolation_preview(
                project_id=project_id,
                object_ids=[object_id] if object_id is not None else None,
            )
            if not preview["gap_count"]:
                return Response({
                    "success": True,
                    "agent": "DATA",
                    "response": (
                        f"Object {object_id} in project {project_id} has no missing gaps "
                        "to interpolate."
                    ),
                    "action_type": None,
                    "request_id": request_id,
                    "execution_log": [
                        {"step": "Interpolation preview", "status": "completed", "agent": "DATA"},
                    ],
                    "usage": get_usage(),
                    "conversation_id": conversation_id,
                })
            action = ConfirmationState().create(preview)
            gap_details = "\n".join(
                f"- Frames {gap.get('start_frame')}–{gap.get('end_frame')} "
                f"({gap.get('gap', 'unknown')} frames)"
                for gap in _preview_gap_records(preview)
            )
            gap_scope = (
                f"Object ID {object_id} in Project {project_id}"
                if object_id is not None
                else f"all objects in Project {project_id}"
            )
            response_text = (
                f"I found {preview['gap_count']} missing trajectory gap(s) for "
                f"{gap_scope}.\n\n"
                f"{gap_details}\n\n"
                "Filling these gaps will modify project data and create an undoable "
                "backend operation.\n\nDo you want to fill the missing trajectory gaps?"
            )
            logger.info(
                "Interpolation preview confirmation created | request_id=%s | project_id=%s | confirmation_id=%s",
                request_id, project_id, action.get("confirmation_id"),
            )
            return Response({
                "success": True,
                "agent": "DATA",
                "response": response_text,
                "action_type": "confirmation_required",
                "action": _frontend_action(action),
                "request_id": request_id,
                "execution_log": [
                    {"step": "Interpolation preview", "status": "completed", "agent": "DATA"},
                ],
                "usage": get_usage(),
                "conversation_id": conversation_id,
            })
        result = RequestRouter().route(
            message,
            project_id=project_id,
            conversation_history=conversation.get("history", []),
            pending_context=conversation.get("pending_data"),
        )
        conversation["history"] = (
            conversation.get("history", [])
            + [
                {"role": "user", "content": serializer.validated_data["message"][:2000]},
                {"role": "assistant", "content": result["response"][:2000]},
            ]
        )[-6:]
        conversation["pending_data"] = result.get("pending_data")
        conversation["pending_link"] = result.get("action")
        ConversationState().save(conversation_id, conversation)
        logger.info(
            "AI request completed | request_id=%s | agent=%s | pending_data=%s | pending_link=%s | usage=%s",
            request_id, result["category"], bool(result.get("pending_data")),
            bool(result.get("action")), result.get("usage") or get_usage(),
        )
        return Response(
            {
                "success": result["category"] != "CLARIFY",
                "agent": result["category"],
                "response": result["response"],
                "action_type": (
                    "candidate_selection_required"
                    if result.get("candidate_selection")
                    else "confirmation_required"
                    if result.get("action")
                    else None
                ),
                "request_id": request_id,
                "execution_log": [
                    {"step": "Request received", "status": "completed"},
                    {"step": "Agent completed", "status": "completed", "agent": result["category"]},
                ],
                "usage": result.get("usage") or get_usage(),
                "candidate_selection": result.get("candidate_selection"),
                "conversation_id": conversation_id,
                "action": _frontend_action(result.get("action")),
            }
        )
    except Exception as error:
        logger.exception("AI request failed | request_id=%s | error_type=%s", request_id, type(error).__name__)
        raise
    finally:
        reset_usage(usage_token)


@api_view(["POST"])
@permission_classes([AllowAny])
def confirm_write(request):
    confirmation_id = request.data.get("confirmation_id")
    if not isinstance(confirmation_id, str) or not confirmation_id.strip():
        return Response({"success": False, "status": "INVALID", "message": "confirmation_id is required."}, status=400)
    logger.info("Write confirmation started | confirmation_id=%s", confirmation_id.strip())
    result = execute_confirmed(confirmation_id.strip())
    logger.info("Write confirmation completed | confirmation_id=%s | status=%s", confirmation_id.strip(), result.get("status"))
    result.setdefault("response", _response_text(result))
    return Response(result)


@api_view(["POST"])
@permission_classes([AllowAny])
def cancel_write(request):
    confirmation_id = request.data.get("confirmation_id")
    if not isinstance(confirmation_id, str) or not confirmation_id.strip():
        return Response({"success": False, "status": "INVALID", "message": "confirmation_id is required."}, status=400)
    logger.info("Write cancellation started | confirmation_id=%s", confirmation_id.strip())
    result = cancel_confirmed(confirmation_id.strip())
    logger.info("Write cancellation completed | confirmation_id=%s | status=%s", confirmation_id.strip(), result.get("status"))
    result.setdefault("response", _response_text(result))
    return Response(result)


@api_view(["POST"])
@permission_classes([AllowAny])
def select_link_candidate(request):
    selection_id = request.data.get("selection_id")
    candidate_id = request.data.get("candidate_id")
    if not isinstance(selection_id, str) or not selection_id.strip():
        return Response({"success": False, "action_type": "link_error", "response": "selection_id is required."}, status=400)
    if not isinstance(candidate_id, int) or isinstance(candidate_id, bool):
        return Response({"success": False, "action_type": "link_error", "response": "candidate_id is required."}, status=400)
    try:
        state = CandidateSelectionState()
        selection = state.get(selection_id.strip())
        if not selection:
            return Response({"success": False, "action_type": "link_error", "response": "This candidate selection is no longer available."}, status=410)
        candidate = next((item for item in selection.get("candidates", []) if item.get("object_id") == candidate_id), None)
        if candidate is None:
            return Response({"success": False, "action_type": "link_error", "response": "That candidate is not available for this request."}, status=400)
        from src.ai_assistant.write.previews import _active_bounds
        source_start, source_end = _active_bounds(selection["project_id"], selection["source_object_id"])
        candidate_start, candidate_end = _active_bounds(selection["project_id"], candidate_id)
        preview = prepare_link_preview(
            project_id=selection["project_id"],
            payload={
                "operation": "link",
                "object_1_id": selection["source_object_id"],
                "object_1_start": source_start,
                "object_1_end": source_end,
                "object_2_id": candidate_id,
                "object_2_start": candidate_start,
                "object_2_end": candidate_end,
            },
        )
        action = ConfirmationState().create(preview)
        state.delete(selection_id.strip())
        logger.info(
            "Candidate selection converted to link confirmation | selection_id=%s | confirmation_id=%s | project_id=%s",
            selection_id.strip(), action.get("confirmation_id"), selection.get("project_id"),
        )
        response = (
            f"Do you want to link Object {candidate_id} into Object {selection['source_object_id']}?\n\n"
            f"- Project ID: {selection['project_id']}\n"
            f"- Existing object end frame: {selection.get('source_end_frame')}\n"
            f"- Suggested object start frame: {candidate.get('start_frame')}\n"
            f"- Coordinate distance: {candidate.get('coordinate_distance', candidate.get('distance'))}"
        )
        return Response({"success": True, "action_type": "confirmation_required", "response": response, "action": _frontend_action(action)})
    except ValidationError as error:
        return Response({"success": False, "action_type": "link_error", "response": f"The selected link is not allowed: {error.detail}"}, status=400)
    except Exception:
        return Response({"success": False, "action_type": "link_error", "response": "The selected link could not be prepared safely."}, status=400)


@api_view(["GET"])
@permission_classes([AllowAny])
def api_key_status(request):
    configuration = get_configuration()
    response = {"configured": bool(configuration), "provider": "anthropic"}
    if configuration:
        response.update({"masked_key": configuration.masked_key, "model": configuration.model})
    return Response(response)


@api_view(["POST", "DELETE"])
@permission_classes([AllowAny])
def configure_api_key(request):
    if request.method == "DELETE":
        remove_configuration()
        return Response({"success": True})
    serializer = ApiKeyConfigurationSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)
    api_key = serializer.validated_data["api_key"]
    model = serializer.validated_data.get("model") or settings.CLAUDE_MODEL
    try:
        validate_key(api_key)
        configuration = save_configuration(api_key, model)
        invalidate_model_cache()
    except AiCredentialError:
        return Response({"detail": "AI credential storage is unavailable."}, status=503)
    return Response({"success": True, "provider": "anthropic", "masked_key": configuration.masked_key, "model": configuration.model})


@api_view(["GET"])
@permission_classes([AllowAny])
def available_models(request):
    try:
        api_key, model = get_configured_key_and_model()
    except AiCredentialError:
        return Response({"detail": "Configured AI credential is unavailable."}, status=503)
    if not api_key:
        return Response({"models": [], "configured": False, "selected_model": None})
    try:
        models = list_models(api_key)
    except Exception:
        return Response({"detail": "Unable to load available Claude models."}, status=502)
    return Response({"models": models, "configured": True, "selected_model": model})


@api_view(["POST"])
@permission_classes([AllowAny])
def models_for_api_key(request):
    serializer = ApiKeyModelsSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)
    try:
        models = list_models(serializer.validated_data["api_key"])
    except Exception:
        return Response({"detail": "Unable to load models for this API key."}, status=400)
    return Response({"models": models, "configured": False})
