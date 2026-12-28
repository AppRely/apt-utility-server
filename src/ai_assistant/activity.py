"""Request-scoped, safe activity events for the AI response contract."""

from contextlib import suppress
from contextvars import ContextVar
from datetime import datetime, timezone
from queue import Full
from uuid import uuid4

_events = ContextVar("ai_activity_events", default=None)


_FRIENDLY_MESSAGES = {
    "router": "Understanding your request",
    "claude:router": "Understanding your request",
    "claude:data": "Analysing your project data",
    "claude:code": "Planning the required changes",
    "claude:chat": "Preparing your response",
    "code": "Planning the required changes",
    "data_tool:find_trajectory_gaps": "Analysing trajectory gaps",
    "data_tool:find_project_trajectory_gaps": "Analysing trajectory data",
    "data_tool:get_project_object_count": "Checking project information",
    "code_tool:search_files": "Reviewing the existing project code",
    "code_tool:search_content": "Reviewing the existing project code",
    "code_tool:read_file": "Reviewing the existing project code",
    "code_tool:read_file_range": "Reviewing the existing project code",
    "code_tool:create_file": "Creating the requested page",
    "code_tool:update_file": "Updating the requested code",
    "link_preview": "Preparing the link operation",
    "interpolation_preview": "Preparing the interpolation operation",
    "request:AI request received": "Preparing your response",
    "request:AI request completed": "Finishing and checking your response",
    "request:AI request failed": "The request could not be completed",
    "request": "Preparing your response",
}


class ActivitySink:
    def __init__(self, queue=None, cancel_event=None):
        self.events = []
        self.queue = queue
        self.cancel_event = cancel_event
        self.closed = False
        self.active_operation_ids = {}

    def _publish(self, event):
        if self.queue is not None and not self.closed:
            with suppress(Full):
                self.queue.put_nowait(("activity", event, None))

    def finalize(self, status):
        """Resolve operations still running once the request is terminal."""
        for index, event in enumerate(self.events):
            if event["status"] == "running":
                resolved = {**event, "status": status, "timestamp": datetime.now(timezone.utc).isoformat()}
                self.events[index] = resolved
                self._publish(resolved)
        self.active_operation_ids.clear()

    def record(self, event):
        key = (event["stage"], event["message"])
        if event["status"] == "running":
            event["id"] = self.active_operation_ids.setdefault(key, str(uuid4()))
        else:
            event["id"] = self.active_operation_ids.pop(key, str(uuid4()))

        for index, existing in enumerate(self.events):
            if existing["id"] == event["id"]:
                if existing == event:
                    return
                self.events[index] = event
                self._publish(event)
                return
        self.events.append(event)
        self._publish(event)

    def close(self):
        self.closed = True


def start_activity(queue=None, cancel_event=None):
    return _events.set(ActivitySink(queue, cancel_event))


def reset_activity(token):
    _events.reset(token)


def record_activity(*, stage, message, status):
    sink = _events.get()
    if sink is not None:
        mapped = _FRIENDLY_MESSAGES.get(f"{stage}:{message}")
        if mapped is None and stage == "claude":
            parts = message.split()
            mapped = _FRIENDLY_MESSAGES.get(f"claude:{parts[1]}") if len(parts) > 1 else None
        if mapped is None and stage in {"code_tool", "data_tool"}:
            tool = message.split()[2] if len(message.split()) > 2 else ""
            mapped = _FRIENDLY_MESSAGES.get(f"{stage}:{tool}")
        if mapped is None and stage == "data_tool":
            mapped = "Running a project data operation"
        elif mapped is None and stage == "code_tool":
            mapped = "Checking the project files"
        message = mapped or _FRIENDLY_MESSAGES.get(stage, message)
        sink.record(
            {"stage": stage, "message": message, "status": status, "timestamp": datetime.now(timezone.utc).isoformat()}
        )


def get_activity():
    sink = _events.get()
    return list(sink.events if sink is not None else [])


def finalize_activity(status="completed"):
    """Resolve any still-running operations and return the final activity list."""
    sink = _events.get()
    if sink is None:
        return []
    sink.finalize(status)
    return _collapse(sink.events)


def _collapse(events):
    """Merge consecutive entries describing the same activity; a failure is never hidden."""
    collapsed = []
    for event in events:
        previous = collapsed[-1] if collapsed else None
        if previous and previous["message"] == event["message"] and previous["stage"] != "request":
            if event["status"] == "failed":
                previous["status"] = "failed"
            elif previous["status"] == "completed" and event["status"] == "running":
                previous["status"] = "running"
            continue
        collapsed.append(dict(event))
    return collapsed
