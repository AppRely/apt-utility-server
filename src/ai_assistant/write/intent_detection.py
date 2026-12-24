import re


def is_gap_request(message):
    lowered = message.lower()
    if re.search(r"\b(?:do\s+not|don't|dont|never)\b.*\b(?:fill|interpolate|repair)\b", lowered):
        return False
    return bool(
        re.search(r"\bmissing\s+(?:frames?|gaps?)\b", lowered)
        or re.search(r"\b(?:fill|interpolate|repair)\b.*\b(?:missing|gap|gaps)\b", lowered)
    )


def requested_object_id(message):
    match = re.search(r"\bobject\s*(?:id)?\s*[:#=]?\s*(\d+)\b", message, re.IGNORECASE)
    return int(match.group(1)) if match else None


def link_object_ids(message):
    if re.search(r"\b(?:do\s+not|don't|dont|never)\s+(?:link|merge)\b", message, re.IGNORECASE):
        return None
    if not re.search(r"\b(?:link|merge)\b", message, re.IGNORECASE):
        return None
    if re.search(r"\b(?:candidate|suggestion|which object)\b", message, re.IGNORECASE):
        return None

    object_matches = re.findall(
        r"\b(?:object(?:\s+id)?|object_id)\s*[:#=]?\s*(\d+)\b",
        message,
        re.IGNORECASE,
    )
    if len(object_matches) == 2:
        return int(object_matches[0]), int(object_matches[1])

    ids_match = re.search(r"\blink\s+object\s+ids?\s*[:=]?\s*(\d+)\s+(?:and|with|,)\s*(\d+)\b", message, re.IGNORECASE)
    if ids_match:
        return int(ids_match.group(1)), int(ids_match.group(2))

    bare_match = re.search(
        r"\b(?:link|merge)\s+(\d+)\s+(?:and|with|into)\s+(\d+)\b",
        message,
        re.IGNORECASE,
    )
    if bare_match:
        return int(bare_match.group(1)), int(bare_match.group(2))
    return None


def object_operation(message):
    """Parse explicit object edits; return None for conversational mentions."""
    m = message.lower()
    op = next((x for x in ("swap", "break", "delete", "clip") if re.search(rf"\b{x}\b", m)), None)
    if not op:
        return None
    ids = re.findall(r"\bobject(?:\s+id)?\s*[:#=]?\s*(\d+)\b", message, re.I)
    ids = [int(x) for x in ids]
    if op == "swap" and len(ids) >= 2:
        frame = re.search(r"(?:from|at|starting(?:\s+from)?)\s+frame\s+(\d+)", m)
        return op, {"object_1_id": ids[0], "object_2_id": ids[1], "current_frame": int(frame.group(1)) if frame else 0}
    if op == "swap":
        # Accept: "swap object id 0 and 2", "swap objects 0 and 2".
        bare = re.search(r"\bswap\s+(?:the\s+)?objects?\s*(?:ids?)?\s*[:#=]?\s*(\d+)\s+(?:and|with)\s+(\d+)", m)
        if not bare:
            bare = re.search(r"\bswap\s+object\s+ids?\s*[:#=]?\s*(\d+)\s+(?:and|with)\s+(\d+)", m)
        if bare:
            frame = re.search(r"(?:from|at|starting(?:\s+from)?)\s+frame\s+(\d+)", m)
            return op, {
                "object_1_id": int(bare.group(1)),
                "object_2_id": int(bare.group(2)),
                "current_frame": int(frame.group(1)) if frame else 0,
            }
    if op in ("clip", "delete") and ids:
        frame = re.search(r"(?:from|between)\s+(\d+)\s+(?:to|through|and)\s+(\d+)", m)
        if frame:
            return op, {"object_id": ids[0], "start_frame": int(frame.group(1)), "end_frame": int(frame.group(2))}
        if op == "delete":
            return op, {"object_id": ids[0]}
    if op == "break" and ids:
        frame = re.search(r"(?:at|on|from)\s+(?:frame\s+)?(\d+)", m)
        if frame:
            kind = "before" if "before" in m else "after"
            return op, {"object_id": ids[0], "break_frame": int(frame.group(1)), "break_type": kind}
    return None


def quick_action_without_ids(message):
    lowered = message.lower()
    if (
        re.search(r"\b(?:find|show|check)\b.*\bmissing\s+(?:frame|frames|gaps)\b", lowered)
        and requested_object_id(message) is None
        and "all objects" not in lowered
    ):
        return "missing_frames"
    if (
        re.search(r"\blink\s+objects?\b", lowered)
        and "object id" not in lowered
        and len(re.findall(r"\bobject(?:\s+id)?\s*[:#=]?\s*\d+\b", message, re.I)) < 2
    ):
        return "link_objects"
    if re.search(r"\btrajectory\s+overview\b", lowered) and requested_object_id(message) is None:
        return "trajectory_overview"
    if (
        re.search(r"\b(?:find|show)\s+(?:link|linking)\s+candidates?\b", lowered)
        and requested_object_id(message) is None
    ):
        return "link_candidates"
    if re.search(r"\bswap\s+objects?\b", lowered) and not re.search(
        r"\bobject(?:\s+id)?\s*[:#=]?\s*\d+", message, re.I
    ):
        return "swap"
    if re.search(r"\bbreak\s+(?:an?\s+)?object\b", lowered) and requested_object_id(message) is None:
        return "break"
    if re.search(r"\bdelete\s+(?:an?\s+)?object\b", lowered) and requested_object_id(message) is None:
        return "delete"
    if re.search(r"\bclip\s+(?:an?\s+)?object\b", lowered) and requested_object_id(message) is None:
        return "clip"
    return None
