"""Deterministic object-edit tools used by the assistant dispatcher."""

from src.video.serializers import (
    BreakObjectSerializer,
    ClipObjectSerializer,
    DeleteObjectSerializer,
    SwapObjectSerializer,
)
from src.video.services.object_deletion_service import ObjectDeletionService


def _run(serializer_class, *, project_id, data, context=None):
    serializer = serializer_class(data=data, context={"project_id": project_id, **(context or {})})
    serializer.is_valid(raise_exception=True)
    result = serializer.swap_data() if serializer_class is SwapObjectSerializer else serializer.save()
    return {"status": "success", "data": result}


def swap_object(*, project_id, object_1_id, object_2_id, current_frame):
    return _run(
        SwapObjectSerializer,
        project_id=project_id,
        data={"object_1_id": object_1_id, "object_2_id": object_2_id, "current_frame": current_frame},
        context={"video_id": project_id},
    )


def break_object(*, project_id, object_id, break_frame, break_type="after"):
    return _run(
        BreakObjectSerializer,
        project_id=project_id,
        data={"object_id": object_id, "break_frame": break_frame},
        context={"break_type": break_type},
    )


def clip_object(*, project_id, object_id, start_frame, end_frame):
    return _run(
        ClipObjectSerializer,
        project_id=project_id,
        data={"object_id": object_id, "start_frame": start_frame, "end_frame": end_frame},
    )


def delete_object(*, project_id, object_id, start_frame, end_frame):
    serializer = DeleteObjectSerializer(
        data={"object_id": object_id, "start_frame": start_frame, "end_frame": end_frame},
        context={"project_id": project_id, "operation_type": "single"},
    )
    serializer.is_valid(raise_exception=True)
    data = serializer.validated_data
    result = ObjectDeletionService.delete_single_object(
        project_id=project_id,
        object_id=data["object_id"],
        start_frame=data["start_frame"],
        end_frame=data["end_frame"],
        object_track=data["obj_track"],
    )
    return {"status": "success", "data": result}
