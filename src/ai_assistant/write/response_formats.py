def format_interpolation_preview(preview):
    scope = preview.get("scope", "the selected trajectories")
    records = []
    for item in preview.get("gaps", []):
        nested = item.get("gaps") if isinstance(item, dict) else None
        records.extend(nested if isinstance(nested, list) else [item])
    details = "\n".join(
        f"- Frames {gap.get('start_frame')}–{gap.get('end_frame')} ({gap.get('gap', 'unknown')} frames)"
        for gap in records
    )
    return (
        f"I found {preview.get('gap_count', len(records))} missing trajectory gap(s) "
        f"for {scope}.\n\n{details}\n\n"
        "Filling these gaps will modify project data and create an undoable "
        "backend operation.\n\nDo you want to fill the missing trajectory gaps?"
    )


def format_code_update_preview(preview):
    relative_path = preview.get("relative_path", "")
    file_name = relative_path.rsplit("/", 1)[-1] or relative_path
    summary = preview.get("summary", "")
    return (
        f"Ready to update {file_name}:\n"
        f"- {summary}\n\n"
        "No changes have been applied yet. Click Confirm Update to save, or Cancel Update to discard."
    )
