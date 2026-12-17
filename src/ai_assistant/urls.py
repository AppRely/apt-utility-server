from django.urls import path

from .views import request_assistant, status

app_name = "ai_assistant"

urlpatterns = [
    path("status/", status, name="status"),
    path("request/", request_assistant, name="request"),
]
