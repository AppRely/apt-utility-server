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
        result = RequestRouter().route(
            serializer.validated_data["message"],
            project_id=serializer.validated_data.get("project_id"),
        )
        return Response(
            {
                "success": result["category"] != "CLARIFY",
                "agent": result["category"],
                "response": result["response"],
                "request_id": None,
                "execution_log": [],
                "usage": result.get("usage") or get_usage(),
            }
        )
    finally:
        reset_usage(usage_token)


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def confirm_write(request):
    confirmation_id = request.data.get("confirmation_id")
    if not isinstance(confirmation_id, str) or not confirmation_id.strip():
        return Response({"success": False, "status": "INVALID", "message": "confirmation_id is required."}, status=400)
    return Response(execute_confirmed(confirmation_id.strip()))


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def cancel_write(request):
    confirmation_id = request.data.get("confirmation_id")
    if not isinstance(confirmation_id, str) or not confirmation_id.strip():
        return Response({"success": False, "status": "INVALID", "message": "confirmation_id is required."}, status=400)
    return Response(cancel_confirmed(confirmation_id.strip()))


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
