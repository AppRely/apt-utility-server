def format_interpolation_preview(preview):
    scope = preview.get("scope", "the selected trajectories")
    records = []
    for item in preview.get("gaps", []):
        nested = item.get("gaps") if isinstance(item, dict) else None
        records.extend(nested if isinstance(nested, list) else [item])
    details = "\n".join(
        f"- Frames {gap.get('start_frame')}–{gap.get('end_frame')} "
        f"({gap.get('gap', 'unknown')} frames)"
        for gap in records
    )
    return (
        f"I found {preview.get('gap_count', len(records))} missing trajectory gap(s) "
        f"for {scope}.\n\n{details}\n\n"
        "Filling these gaps will modify project data and create an undoable "
        "backend operation.\n\nDo you want to fill the missing trajectory gaps?"
    )
