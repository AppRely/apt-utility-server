from django.urls import path

from .views import cancel_write, confirm_write, request_assistant, status

app_name = "ai_assistant"

urlpatterns = [
    path("status/", status, name="status"),
    path("request/", request_assistant, name="request"),
    path("write/confirm/", confirm_write, name="write-confirm"),
    path("write/cancel/", cancel_write, name="write-cancel"),
]
