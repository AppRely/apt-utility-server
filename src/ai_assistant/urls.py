from django.urls import path

from .views import (
    api_key_status,
    available_models,
    cancel_write,
    configure_api_key,
    confirm_write,
    conversation_detail,
    conversations,
    models_for_api_key,
    request_assistant,
    select_link_candidate,
    status,
)

app_name = "ai_assistant"

urlpatterns = [
    path("status/", status, name="status"),
    path("request/", request_assistant, name="request"),
    path("conversations/", conversations, name="conversations"),
    path("conversations/<uuid:conversation_id>/", conversation_detail, name="conversation-detail"),
    path("write/confirm/", confirm_write, name="write-confirm"),
    path("write/cancel/", cancel_write, name="write-cancel"),
    path("link/select/", select_link_candidate, name="link-select"),
    path("api-key/status/", api_key_status, name="api-key-status"),
    path("api-key/", configure_api_key, name="api-key-configure"),
    path("models/", available_models, name="models"),
    path("models/discover/", models_for_api_key, name="models-discover"),
]
