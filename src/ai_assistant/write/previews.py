import logging

from django.db.models import Max, Min
from rest_framework.exceptions import ValidationError

from src.ai_assistant.context.project_context import validate_project_context
from src.video.models import FrameObject
from src.video.serializers import (
    InterpolateAllTrajectoriesSerializer,
    LinkObjectSerializer,
)
from src.video.services.project_trajectory_gap_service import ProjectTrajectoryGapService
from src.video.services.trajectory_gap_service import TrajectoryGapService

logger = logging.getLogger(__name__)


def prepare_link_preview(*, project_id, payload):
    """Validate a link request and return a mutation-free confirmation preview."""
    logger.info("Link preview started | project_id=%s", project_id)
    context = validate_project_context(project_id)
    if not isinstance(payload, dict):
        raise ValidationError({"payload": "Link payload must be an object."})

    serializer = LinkObjectSerializer(data=payload, context={"project_id": context.project.project_id})
    serializer.is_valid(raise_exception=True)
    data = serializer.validated_data

    if data.get("operation") == "bulk_link":
        objects = data["objects"]
        return {
            "action_kind": "link",
            "operation": "bulk_link",
            "project_id": context.project.project_id,
            "objects": [
                {
                    "object_id": item["object_id"],
                    "start_frame": item["start_frame"],
                    "end_frame": item["end_frame"],
                }
                for item in objects
            ],
            "expected_changes": "Reassign the selected object frame ranges to the surviving object.",
            "mutates_data": True,
        }

    return {
        "action_kind": "link",
        "operation": data.get("operation", "link"),
        "project_id": context.project.project_id,
        "object_1_id": data["object_1_id"],
        "object_1_start": data["object_1_start"],
        "object_1_end": data["object_1_end"],
        "object_2_id": data["object_2_id"],
        "object_2_start": data["object_2_start"],
        "object_2_end": data["object_2_end"],
        "preferred_object": data.get("preferred_object"),
        "expected_changes": (
            "Merge object 2 into object 1."
            if data.get("operation", "link") == "link"
            else "Merge the selected overlap using the preferred object."
        ),
        "mutates_data": True,
    }


def _active_bounds(project_id, object_id):
    bounds = FrameObject.objects.filter(
        frame__project_id_id=project_id,
        object_id=object_id,
        is_active=True,
    ).aggregate(
        start_frame=Min("frame__frame_no"),
        end_frame=Max("frame__frame_no"),
    )
    if bounds["start_frame"] is None or bounds["end_frame"] is None:
        raise ValidationError({"object_id": "Active object does not exist in this project."})
    return bounds["start_frame"], bounds["end_frame"]


def prepare_interpolation_preview(*, project_id, object_ids=None):
    """Return a read-only gap summary for a future interpolation operation."""
    logger.info("Interpolation preview started | project_id=%s | selected=%s", project_id, bool(object_ids))
    context = validate_project_context(project_id)
    payload = {} if object_ids is None else {"object_ids": object_ids}
    serializer = InterpolateAllTrajectoriesSerializer(
        data=payload,
        context={"project_id": context.project.project_id},
    )
    serializer.is_valid(raise_exception=True)
    selected_ids = serializer.validated_data.get("object_ids")

    if selected_ids is None:
        gap_result = ProjectTrajectoryGapService.find(project_id=context.project.project_id)
        gaps = gap_result.get("objects", [])
        scope = "all active trajectories"
    else:
        gaps = []
        for object_id in selected_ids:
            start_frame, end_frame = _active_bounds(context.project.project_id, object_id)
            result = TrajectoryGapService.find(
                project_id=context.project.project_id,
                object_id=object_id,
            )
            if result.get("gaps"):
                gaps.append(
                    {
                        "object_id": object_id,
                        "start_frame": start_frame,
                        "end_frame": end_frame,
                        "largest_gap": result.get("largest_gap"),
                        "gaps": result.get("gaps", []),
                    }
                )
        scope = "selected trajectories"

    total_gaps = sum(len(item.get("gaps", [])) for item in gaps)
    return {
        "action_kind": "interpolation",
        "project_id": context.project.project_id,
        "object_ids": selected_ids,
        "scope": scope,
        "gap_count": total_gaps,
        "gaps": gaps,
        "expected_changes": "Create interpolated frame data for the reported internal gaps.",
        "mutates_data": True,
    }


def prepare_code_update_preview(*, project, relative_path, new_content, expected_sha256, diff_preview, summary):
    """Build a mutation-free confirmation preview for updating an existing codebase file."""
    return {
        "action_kind": "code_update",
        "project_id": 0,
        "project": project,
        "relative_path": relative_path,
        "new_content": new_content,
        "expected_sha256": expected_sha256,
        "diff_preview": diff_preview,
        "summary": summary,
        "mutates_data": True,
    }
