"""Request-scoped, safe activity events for the AI response contract."""

from contextvars import ContextVar
from datetime import datetime, timezone

_events = ContextVar("ai_activity_events", default=None)


def start_activity():
    return _events.set([])


def reset_activity(token):
    _events.reset(token)


def record_activity(*, stage, message, status):
    events = _events.get()
    if events is not None:
        events.append(
            {"stage": stage, "message": message, "status": status, "timestamp": datetime.now(timezone.utc).isoformat()}
        )


def get_activity():
    return list(_events.get() or [])
