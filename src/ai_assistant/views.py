from django.conf import settings
from drf_yasg.utils import swagger_auto_schema
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response

from .agents.router import RequestRouter
from .claude.token_tracking import get_usage, reset_usage, start_usage_tracking
from .serializers import AiRequestSerializer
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
