_PAYLOAD_KEYS = (
    "object_id",
    "object_ids",
    "object_1_id",
    "object_1_start",
    "object_1_end",
    "object_2_id",
    "object_2_start",
    "object_2_end",
    "gap_count",
    "gaps",
    "scope",
    "project",
    "relative_path",
    "summary",
    "diff_preview",
)


def frontend_action(action):
    """Translate the durable confirmation record to the POC/frontend shape."""
    if not action:
        return None
    payload = action.get("payload") or {}
    result = {
        "action_id": action.get("confirmation_id"),
        "project_id": payload.get("project_id"),
        "action_kind": action.get("action_kind"),
    }
    for key in _PAYLOAD_KEYS:
        if key in payload:
            result[key] = payload[key]
    return result
