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
    project = preview.get("project", "codebase")
    relative_path = preview.get("relative_path", "")
    summary = preview.get("summary", "")
    diff_preview = preview.get("diff_preview", "")
    return (
        f"Proposed update to existing {project} file `{relative_path}`:\n"
        f"- Change: {summary}\n\n"
        f"```diff\n{diff_preview}\n```\n\n"
        "No files have been modified yet. Do you want to apply this update?"
    )
