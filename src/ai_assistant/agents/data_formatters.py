"""Deterministic DATA answers for simple, complete tool results (no Claude call needed).

Every formatter returns None when the result is missing an expected field or is not a plain, complete
answer, and the DATA agent then keeps its normal Claude path. Nothing here guesses or infers a value.
"""

import json
import re

MAX_TABLE_ROWS = 50
MAX_GAPS_LISTED_PER_OBJECT = 10

# Questions that combine several asks, compare, explain or analyse need Claude's reasoning.
_NEEDS_REASONING = re.compile(
    r"\b(and|then|also|plus|as well|compare|comparison|versus|vs|why|explain|differ\w*|recommend\w*|should|"
    r"summar\w*|analy\w*|average|trend|mean|median|percent\w*|ratio|correlat\w*|best|worst|likely|suggest\w*|"
    r"which one)\b",
    re.IGNORECASE,
)


def is_simple_lookup(message):
    """True for a single, plain retrieval request that a table or sentence can answer completely."""
    return isinstance(message, str) and message.count("?") <= 1 and not _NEEDS_REASONING.search(message)


def _is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def _plural(count, singular, plural=None):
    return singular if count == 1 else (plural or f"{singular}s")


def _frames(gap):
    return f"{gap['start_frame']}–{gap['end_frame']} ({gap['gap']} frames)"


def _valid_gap(gap):
    return isinstance(gap, dict) and all(_is_int(gap.get(key)) for key in ("start_frame", "end_frame", "gap"))


def _object_count(data, arguments):
    project_id, count = data.get("project_id"), data.get("object_count")
    if not (_is_int(project_id) and _is_int(count)):
        return None
    return f"Project {project_id} has {count} active {_plural(count, 'object')}."


def _trajectory_lengths(data, arguments):
    project_id, rows = data.get("project_id"), data.get("trajectories")
    ordering = {"length_desc": "longest first", "length_asc": "shortest first"}.get(data.get("ordering"))
    if not (_is_int(project_id) and isinstance(rows, list) and ordering):
        return None
    for row in rows:
        keys = ("object_id", "first_frame", "last_frame", "length")
        if not (isinstance(row, dict) and all(_is_int(row.get(key)) for key in keys)):
            return None
    if not rows:
        return f"No active trajectories were returned for Project {project_id} with the requested filters."
    lines = [f"**Trajectory Lengths** (Project {project_id}, {ordering})", ""]
    filters = [
        f"{label} {arguments[key]} frames"
        for key, label in (("min_length", "minimum length"), ("max_length", "maximum length"))
        if isinstance(arguments, dict) and _is_int(arguments.get(key))
    ]
    if filters:
        lines += ["Filters: " + ", ".join(filters), ""]
    lines += ["| Object ID | First frame | Last frame | Length (frames) |", "| --- | --- | --- | --- |"]
    lines += [
        f"| {row['object_id']} | {row['first_frame']} | {row['last_frame']} | {row['length']} |"
        for row in rows[:MAX_TABLE_ROWS]
    ]
    lines.append("")
    if len(rows) > MAX_TABLE_ROWS:
        lines.append(f"Showing the first {MAX_TABLE_ROWS} of {len(rows)} returned trajectories.")
    if data.get("truncated"):
        lines.append(f"The result was limited to {len(rows)} trajectories and more exist, so this list is incomplete.")
    elif len(rows) <= MAX_TABLE_ROWS:
        lines.append(f"{len(rows)} {_plural(len(rows), 'trajectory', 'trajectories')} returned.")
    return "\n".join(lines).rstrip()


def _coordinate(value):
    return "not available" if value is None else json.dumps(value, separators=(", ", ": "), default=str)


def _match_line(label, object_id, score=None, uncertainty=None):
    if object_id is None:
        return f"- {label}: none recorded"
    details = [f"score {score}"] if score is not None else []
    if uncertainty is not None:
        details.append(f"uncertainty {uncertainty}")
    return f"- {label}: Object {object_id}" + (f" ({', '.join(details)})" if details else "")


def _unique_ids(data, arguments):
    project_id, object_id, objects = data.get("project_id"), data.get("object_id"), data.get("objects")
    if not (_is_int(project_id) and _is_int(object_id) and isinstance(objects, list)):
        return None
    if not objects:
        return f"No active trajectory data was returned for Object {object_id} in Project {project_id}."
    if len(objects) != 1 or not isinstance(objects[0], dict):
        return None
    row = objects[0]
    if not all(_is_int(row.get(key)) for key in ("start_frame", "end_frame", "N_frame", "trk_len")):
        return None
    others = row.get("other_matches")
    if not isinstance(others, list) or not all(
        isinstance(item, dict) and _is_int(item.get("object_id")) and _is_int(item.get("rank")) for item in others
    ):
        return None
    lines = ["**Trajectory Details**", "", f"- Project ID: {project_id}", f"- Object ID: {object_id}"]
    if isinstance(arguments, dict) and _is_int(arguments.get("start_frame")) and _is_int(arguments.get("end_frame")):
        lines.append(
            f"- Frame range requested: {arguments['start_frame']}–{arguments['end_frame']} "
            "(the values below cover only this range)"
        )
    lines += [
        "",
        "| Start frame | End frame | Number of frames | Trajectory length | Start coordinate | End coordinate |",
        "| --- | --- | --- | --- | --- | --- |",
        f"| {row['start_frame']} | {row['end_frame']} | {row['N_frame']} | {row['trk_len']} | "
        f"{_coordinate(row.get('start_coordinate'))} | {_coordinate(row.get('end_coordinate'))} |",
        "",
        "**Linking fields**",
        _match_line(
            "best_match", row.get("best_match"), row.get("best_match_score"), row.get("best_match_uncertainty")
        ),
        _match_line("second_match", row.get("second_match"), row.get("second_match_score")),
    ]
    if others:
        listed = ", ".join(
            f"Object {item['object_id']} (rank {item['rank']}, score {item.get('match_score')})" for item in others
        )
        lines.append(f"- other_matches: {listed}")
    else:
        lines.append("- other_matches: none recorded")
    return "\n".join(lines)


def _trajectory_gaps(data, arguments):
    project_id, object_id, gaps = data.get("project_id"), data.get("object_id"), data.get("gaps")
    if not (_is_int(project_id) and _is_int(object_id) and isinstance(gaps, list)) or gaps:
        return None  # gaps that exist are handled by the confirmation-preview path, not here
    return f"No missing-frame gaps were found for Object {object_id} in Project {project_id}; there is nothing to fill."


def _project_gaps(data, arguments):
    project_id, objects = data.get("project_id"), data.get("objects")
    checked, with_gaps = data.get("objects_checked"), data.get("objects_with_gaps")
    if not (_is_int(project_id) and isinstance(objects, list) and _is_int(checked) and _is_int(with_gaps)):
        return None
    if not objects:
        if with_gaps == 0:
            return (
                f"No missing-frame gaps were found in Project {project_id} ({checked} "
                f"{_plural(checked, 'object')} checked); there is nothing to fill."
            )
        return None
    for item in objects:
        if not (
            isinstance(item, dict)
            and _is_int(item.get("object_id"))
            and _is_int(item.get("total_missing_frames"))
            and isinstance(item.get("gaps"), list)
            and item["gaps"]
            and all(_valid_gap(gap) for gap in item["gaps"])
        ):
            return None
    lines = [
        f"**Trajectory Gaps** (Project {project_id})",
        "",
        f"Checked {checked} {_plural(checked, 'object')}; {with_gaps} "
        f"{_plural(with_gaps, 'has', 'have')} missing-frame gaps.",
        "",
    ]
    for item in objects[:MAX_TABLE_ROWS]:
        shown = item["gaps"][:MAX_GAPS_LISTED_PER_OBJECT]
        text = ", ".join(_frames(gap) for gap in shown)
        if len(item["gaps"]) > len(shown):
            text += f", and {len(item['gaps']) - len(shown)} more"
        count = len(item["gaps"])
        lines.append(
            f"- Object {item['object_id']}: {count} {_plural(count, 'gap')}, "
            f"{item['total_missing_frames']} missing {_plural(item['total_missing_frames'], 'frame')}; "
            f"frames {text}"
        )
    lines.append("")
    if len(objects) > MAX_TABLE_ROWS:
        lines.append(f"Showing the first {MAX_TABLE_ROWS} of {len(objects)} returned objects.")
    if data.get("truncated"):
        returned = data.get("returned_count", len(objects))
        lines.append(
            f"Showing {returned} of {with_gaps} objects with gaps (result limit applied); this list is incomplete."
        )
    return "\n".join(lines).rstrip()


_FORMATTERS = {
    "get_project_object_count": _object_count,
    "get_trajectory_lengths": _trajectory_lengths,
    "get_unique_ids": _unique_ids,
    "find_trajectory_gaps": _trajectory_gaps,
    "find_project_trajectory_gaps": _project_gaps,
}


def format_data_result(tool_name, data, arguments):
    """Deterministic answer text for one successful tool result, or None to use Claude."""
    formatter = _FORMATTERS.get(tool_name)
    if formatter is None or not isinstance(data, dict) or "data_truncated" in data:
        return None
    try:
        return formatter(data, arguments)
    except (KeyError, TypeError, ValueError):
        return None
