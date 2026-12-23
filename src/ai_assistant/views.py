import json
import logging
from contextlib import suppress
from queue import Empty, Full, Queue
from threading import Event, Thread
from uuid import uuid4

from django.conf import settings
from django.db import close_old_connections
from django.http import StreamingHttpResponse
from rest_framework.decorators import api_view, permission_classes
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from .activity import finalize_activity, record_activity, reset_activity, start_activity
from .agents.chat_agent import ChatAgent
from .agents.router import RequestRouter
from .claude.configuration import (
    AiCredentialError,
    get_configured_key_and_model,
    list_models,
    mask_key,
    remove_configuration,
    save_configuration,
    update_model_configuration,
    validate_key,
)
from .claude.token_tracking import get_usage, reset_usage, start_usage_tracking
from .conversation_state import ConversationState
from .models import Conversation, ConversationMessage
from .serializers import (
    AiRequestSerializer,
    ApiKeyConfigurationSerializer,
    ApiKeyModelsSerializer,
    ConversationSerializer,
)
from .write.candidate_selection import CandidateSelectionState
from .write.confirmation_state import ConfirmationState
from .write.executor import cancel_confirmed, execute_confirmed
from .write.frontend_actions import frontend_action
from .write.intent_dispatcher import dispatch_write_intent
from .write.previews import _active_bounds, prepare_link_preview

logger = logging.getLogger(__name__)


def _response_text(payload):
    return payload.get("response") or payload.get("message")


def _persist_assistant_response(conversation, response_text):
    """Persist a meaningful assistant response and refresh conversation metadata."""
    if isinstance(response_text, str) and response_text.strip():
        ConversationMessage.objects.create(
            conversation=conversation,
            role="assistant",
            content=response_text,
        )
    conversation.save(update_fields=["title", "updated_at"])


@api_view(["GET"])
@permission_classes([AllowAny])
def status(request):
    api_key, model = get_configured_key_and_model()
    configured = bool(api_key and model)
    return Response(
        {
            "success": True,
            "app": "ai_assistant",
            "enabled": settings.AI_ENABLED,
            "data_agent_enabled": settings.AI_DATA_AGENT_ENABLED,
            "code_agent_enabled": settings.AI_CODE_AGENT_ENABLED,
            "configured": configured,
            "model": model if configured else None,
        }
    )


def _owned(conversation_id, client_id):
    try:
        return Conversation.objects.get(id=conversation_id, client_id=client_id)
    except (Conversation.DoesNotExist, ValueError):
        return None


@api_view(["GET", "POST"])
@permission_classes([AllowAny])
def conversations(request):
    serializer = ConversationSerializer(data=request.data if request.method == "POST" else request.query_params)
    serializer.is_valid(raise_exception=True)
    client_id = serializer.validated_data["client_id"]
    if request.method == "POST":
        conversation = Conversation.objects.create(
            client_id=client_id, title=serializer.validated_data.get("title", "New conversation")
        )
        return Response({"conversation_id": str(conversation.id), "title": conversation.title}, status=201)
    return Response(
        {
            "conversations": [
                {"conversation_id": str(c.id), "title": c.title, "updated_at": c.updated_at}
                for c in Conversation.objects.filter(client_id=client_id).order_by("-updated_at")
            ]
        }
    )


@api_view(["GET", "PATCH", "DELETE"])
@permission_classes([AllowAny])
def conversation_detail(request, conversation_id):
    serializer = ConversationSerializer(data=request.data or request.query_params)
    serializer.is_valid(raise_exception=True)
    conversation = _owned(conversation_id, serializer.validated_data["client_id"])
    if not conversation:
        return Response({"error": "Conversation not found."}, status=404)
    if request.method == "GET":
        return Response(
            {
                "conversation_id": str(conversation.id),
                "title": conversation.title,
                "created_at": conversation.created_at,
                "updated_at": conversation.updated_at,
                "messages": [
                    {
                        "id": m.id,
                        "role": m.role,
                        "content": m.content,
                        "metadata": m.metadata,
                        "created_at": m.created_at,
                    }
                    for m in conversation.messages.order_by("created_at")
                ],
            }
        )
    if request.method == "PATCH":
        conversation.title = serializer.validated_data.get("title", conversation.title)[:200]
        conversation.save(update_fields=["title", "updated_at"])
        return Response({"conversation_id": str(conversation.id), "title": conversation.title})
    conversation.delete()
    return Response(status=204)


def _process_ai_request(request, activity_queue=None, cancel_event=None):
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
    activity_token = start_activity(activity_queue, cancel_event)
    try:
        request_id = str(uuid4())
        record_activity(stage="request", message="AI request received", status="completed")
        logger.info(
            "AI request received | request_id=%s | project_id=%s",
            request_id,
            serializer.validated_data.get("project_id"),
        )
        client_id = serializer.validated_data["client_id"]
        durable = (
            _owned(serializer.validated_data.get("conversation_id"), client_id)
            if serializer.validated_data.get("conversation_id")
            else None
        )
        if serializer.validated_data.get("conversation_id") and not durable:
            return Response(
                {"success": False, "response": "Conversation not found.", "request_id": request_id}, status=404
            )
        durable = durable or Conversation.objects.create(client_id=client_id)
        conversation_id, conversation = ConversationState().get_or_create(str(durable.id))
        if not conversation.get("history"):
            conversation["history"] = list(durable.messages.order_by("-created_at")[:6].values("role", "content"))[::-1]
        message = serializer.validated_data["message"]
        ConversationMessage.objects.create(conversation=durable, role="user", content=message)
        if durable.title == "New conversation":
            durable.title = message[:80].strip() or "New conversation"
        project_id = serializer.validated_data.get("project_id")
        deterministic_response = dispatch_write_intent(
            message=message,
            project_id=project_id,
            request_id=request_id,
            conversation_id=conversation_id,
            usage=get_usage,
        )
        if deterministic_response is not None:
            _persist_assistant_response(durable, deterministic_response.data.get("response"))
            deterministic_ok = bool(deterministic_response.data.get("success"))
            record_activity(
                stage="request",
                message="AI request completed" if deterministic_ok else "AI request failed",
                status="completed" if deterministic_ok else "failed",
            )
            deterministic_response.data["activity_logs"] = finalize_activity(
                "completed" if deterministic_ok else "failed"
            )
            return deterministic_response
        simple_response = ChatAgent.simple_response(message)
        if simple_response is not None:
            record_activity(stage="request", message="AI request completed", status="completed")
            conversation["history"] = (
                conversation.get("history", [])
                + [
                    {"role": "user", "content": message[:2000]},
                    {"role": "assistant", "content": simple_response[:2000]},
                ]
            )[-6:]
            ConversationState().save(conversation_id, conversation)
            _persist_assistant_response(durable, simple_response)
            return Response(
                {
                    "success": True,
                    "agent": "CHAT",
                    "response": simple_response,
                    "action_type": None,
                    "request_id": request_id,
                    "execution_log": [
                        {"step": "Request received", "status": "completed"},
                        {"step": "Agent completed", "status": "completed", "agent": "CHAT"},
                    ],
                    "usage": get_usage(),
                    "candidate_selection": None,
                    "conversation_id": conversation_id,
                    "action": None,
                    "activity_logs": finalize_activity("completed"),
                }
            )
        result = RequestRouter().route(
            message,
            project_id=project_id,
            conversation_history=conversation.get("history", []),
            pending_context=conversation.get("pending_data"),
        )
        conversation["history"] = (
            conversation.get("history", [])
            + [{"role": "user", "content": message[:2000]}, {"role": "assistant", "content": result["response"][:2000]}]
        )[-6:]
        conversation["pending_data"] = result.get("pending_data")
        conversation["pending_link"] = result.get("action")
        ConversationState().save(conversation_id, conversation)
        _persist_assistant_response(durable, result.get("response"))
        record_activity(stage="request", message="AI request completed", status="completed")
        return Response(
            {
                "success": result["category"] != "CLARIFY",
                "agent": result["category"],
                "response": result["response"],
                "action_type": "candidate_selection_required"
                if result.get("candidate_selection")
                else "confirmation_required"
                if result.get("action")
                else None,
                "request_id": request_id,
                "execution_log": [
                    {"step": "Request received", "status": "completed"},
                    {"step": "Agent completed", "status": "completed", "agent": result["category"]},
                ],
                "usage": result.get("usage") or get_usage(),
                "candidate_selection": result.get("candidate_selection"),
                "conversation_id": conversation_id,
                "action": frontend_action(result.get("action")),
                "activity_logs": finalize_activity("completed"),
                "preview_url": result.get("preview_url"),
                "preview_title": result.get("preview_title"),
            }
        )
    except Exception as error:
        record_activity(stage="request", message="AI request failed", status="failed")
        finalize_activity("failed")
        logger.exception("AI request failed | request_id=%s | error_type=%s", request_id, type(error).__name__)
        raise
    finally:
        reset_activity(activity_token)
        reset_usage(usage_token)


@api_view(["POST"])
@permission_classes([AllowAny])
def request_assistant(request):
    events = Queue(maxsize=100)
    cancel_event = Event()
    sentinel = object()

    def worker():
        try:
            close_old_connections()
            response = _process_ai_request(request, events, cancel_event)
            events.put(("final", response.data, response.status_code))
        except Exception:
            events.put(("error", {"success": False, "response": "The AI request could not be completed safely."}, 500))
        finally:
            close_old_connections()
            with suppress(Full):
                events.put_nowait(("done", sentinel, None))

    Thread(target=worker, name="ai-request", daemon=True).start()

    def stream():
        yield ": connected\n\n"
        try:
            while True:
                try:
                    kind, payload, _status = events.get(timeout=30)
                except Empty:
                    continue
                if kind == "done":
                    return
                name = "activity" if kind == "activity" else "final" if kind == "final" else "error"
                yield f"event: {name}\ndata: {json.dumps(payload, default=str)}\n\n"
        except GeneratorExit:
            cancel_event.set()
            raise

    response = StreamingHttpResponse(stream(), content_type="text/event-stream")
    response["Cache-Control"] = "no-cache"
    response["X-Accel-Buffering"] = "no"
    return response


@api_view(["POST"])
@permission_classes([AllowAny])
def confirm_write(request):
    confirmation_id = request.data.get("confirmation_id")
    if not isinstance(confirmation_id, str) or not confirmation_id.strip():
        return Response({"success": False, "status": "INVALID", "message": "confirmation_id is required."}, status=400)
    logger.info("Write confirmation started | confirmation_id=%s", confirmation_id.strip())
    result = execute_confirmed(confirmation_id.strip())
    logger.info(
        "Write confirmation completed | confirmation_id=%s | status=%s", confirmation_id.strip(), result.get("status")
    )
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
    logger.info(
        "Write cancellation completed | confirmation_id=%s | status=%s", confirmation_id.strip(), result.get("status")
    )
    result.setdefault("response", _response_text(result))
    return Response(result)


@api_view(["POST"])
@permission_classes([AllowAny])
def select_link_candidate(request):
    selection_id = request.data.get("selection_id")
    candidate_id = request.data.get("candidate_id")
    if not isinstance(selection_id, str) or not selection_id.strip():
        return Response(
            {"success": False, "action_type": "link_error", "response": "selection_id is required."}, status=400
        )
    if not isinstance(candidate_id, int) or isinstance(candidate_id, bool):
        return Response(
            {"success": False, "action_type": "link_error", "response": "candidate_id is required."}, status=400
        )
    try:
        state = CandidateSelectionState()
        selection = state.get(selection_id.strip())
        if not selection:
            return Response(
                {
                    "success": False,
                    "action_type": "link_error",
                    "response": "This candidate selection is no longer available.",
                },
                status=410,
            )
        candidate = next(
            (item for item in selection.get("candidates", []) if item.get("object_id") == candidate_id), None
        )
        if candidate is None:
            return Response(
                {
                    "success": False,
                    "action_type": "link_error",
                    "response": "That candidate is not available for this request.",
                },
                status=400,
            )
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
            selection_id.strip(),
            action.get("confirmation_id"),
            selection.get("project_id"),
        )
        response = (
            f"Do you want to link Object {candidate_id} into Object {selection['source_object_id']}?\n\n"
            f"- Project ID: {selection['project_id']}\n"
            f"- Existing object end frame: {selection.get('source_end_frame')}\n"
            f"- Suggested object start frame: {candidate.get('start_frame')}\n"
            f"- Coordinate distance: {candidate.get('coordinate_distance', candidate.get('distance'))}"
        )
        return Response(
            {
                "success": True,
                "action_type": "confirmation_required",
                "response": response,
                "action": frontend_action(action),
            }
        )
    except ValidationError as error:
        return Response(
            {
                "success": False,
                "action_type": "link_error",
                "response": f"The selected link is not allowed: {error.detail}",
            },
            status=400,
        )
    except Exception:
        return Response(
            {
                "success": False,
                "action_type": "link_error",
                "response": "The selected link could not be prepared safely.",
            },
            status=400,
        )


@api_view(["GET"])
@permission_classes([AllowAny])
def api_key_status(request):
    api_key, model = get_configured_key_and_model()
    configured = bool(api_key)
    return Response(
        {
            "configured": configured,
            "provider": "anthropic",
            "masked_key": mask_key(api_key) if configured else None,
            "model": model if configured and model else None,
        }
    )


@api_view(["POST", "DELETE"])
@permission_classes([AllowAny])
def configure_api_key(request):
    if request.method == "DELETE":
        remove_configuration()
        return Response({"success": True})
    serializer = ApiKeyConfigurationSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)
    api_key = serializer.validated_data.get("api_key")
    requested_model = serializer.validated_data.get("model")
    current_key, current_model = get_configured_key_and_model()
    model = requested_model or current_model
    try:
        if api_key:
            validate_key(api_key)
            masked_key = save_configuration(api_key, model)
        else:
            if not current_key:
                return Response({"detail": "An API key is required before selecting a model."}, status=400)
            models = list_models(current_key)
            if model not in models:
                return Response(
                    {"detail": "The selected Claude model is not available for the configured API key."}, status=400
                )
            update_model_configuration(model)
            masked_key = mask_key(current_key)
    except AiCredentialError:
        return Response({"detail": "Anthropic API key validation failed."}, status=400)
    return Response(
        {"success": True, "provider": "anthropic", "masked_key": masked_key, "model": model},
    )


@api_view(["GET"])
@permission_classes([AllowAny])
def available_models(request):
    api_key, model = get_configured_key_and_model()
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
