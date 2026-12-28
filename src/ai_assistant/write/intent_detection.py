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

    bare_match = re.search(
        r"\b(?:link|merge)\s+(\d+)\s+(?:and|with|into)\s+(\d+)\b",
        message,
        re.IGNORECASE,
    )
    if bare_match:
        return int(bare_match.group(1)), int(bare_match.group(2))
    return None
