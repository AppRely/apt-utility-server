"""AI-only interpretation of the existing interpolation service result."""


def verify_selected_interpolation_result(*, requested_object_ids, result):
    """Return strict per-object evidence without changing the video service API.

    The existing service reports the number of tracks processed and explicit
    skipped rows, but does not expose per-object processed IDs. A selected
    operation is accepted only when its processed count exactly matches the
    requested set and no requested object appears in skipped rows.
    """
    requested = set(requested_object_ids)
    if not isinstance(result, dict):
        return {"verified": False, "processed_object_ids": [], "skipped_object_ids": list(requested)}

    skipped_rows = result.get("skipped")
    if not isinstance(skipped_rows, list):
        return {"verified": False, "processed_object_ids": [], "skipped_object_ids": list(requested)}
    skipped_ids = {row.get("object_id") for row in skipped_rows if isinstance(row, dict)}
    skipped_ids.discard(None)
    processed_count = result.get("total_trajectories_processed")
    complete = processed_count == len(requested) and not (requested & skipped_ids)
    return {
        "verified": complete,
        "processed_object_ids": sorted(requested) if complete else [],
        "skipped_object_ids": sorted(requested & skipped_ids),
    }
