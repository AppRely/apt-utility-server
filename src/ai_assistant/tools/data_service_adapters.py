from rest_framework.exceptions import ValidationError

from src.ai_assistant.context.project_context import validate_project_context
from src.video.serializers import ObjectTrackDetailsSerializer, TrajectoryClipSuggestionRequestSerializer
from src.video.services.frame_info_service import FrameInfoService
from src.video.services.frame_object_range_service import FrameObjectRangeService
from src.video.services.next_link_candidate_service import NextLinkCandidateService
from src.video.services.project_trajectory_gap_service import ProjectTrajectoryGapService
from src.video.services.trajectory_clip_suggestion_service import TrajectoryClipSuggestionService
from src.video.services.trajectory_gap_service import TrajectoryGapService
from src.video.services.trajectory_length_service import TrajectoryLengthService
from src.video.services.unique_ids_service import UniqueIdsService

MAX_LIMIT = 100
MAX_FRAME_RANGE = 900


def _integer(value, name, minimum=None):
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValidationError({name: "Must be an integer."})
    if minimum is not None and value < minimum:
        raise ValidationError({name: f"Must be at least {minimum}."})
    return value


def _limit(value, default=20, maximum=MAX_LIMIT):
    value = default if value is None else value
    if value < 1 or value > maximum:
        raise ValidationError({"limit": f"limit must be between 1 and {maximum}."})
    return value


def _frame_range(start_frame, end_frame):
    if start_frame is None or end_frame is None:
        raise ValidationError({"frame_range": "start_frame and end_frame are required."})
    if start_frame < 0 or end_frame < start_frame:
        raise ValidationError({"frame_range": "Invalid frame range."})
    if end_frame - start_frame + 1 > MAX_FRAME_RANGE:
        raise ValidationError({"frame_range": "Frame range cannot exceed 900 frames."})
    return start_frame, end_frame


def get_project_object_count(*, project_id):
    _integer(project_id, "project_id", 1)
    validate_project_context(project_id)
    result = UniqueIdsService.fetch(project_id=project_id)
    return {"project_id": project_id, "object_count": len(result.get("objects", []))}


def get_unique_ids(*, project_id, object_id, start_frame=None, end_frame=None):
    _integer(project_id, "project_id", 1)
    _integer(object_id, "object_id", 0)
    validate_project_context(project_id, object_id)
    if (start_frame is None) != (end_frame is None):
        raise ValidationError({"frame_range": "start_frame and end_frame must be supplied together."})
    if start_frame is not None:
        _frame_range(start_frame, end_frame)
    result = UniqueIdsService.fetch(project_id=project_id, start_frame=start_frame, end_frame=end_frame)
    return {
        "project_id": project_id,
        "object_id": object_id,
        "objects": [row for row in result.get("objects", []) if row.get("object_id") == object_id],
    }


def find_trajectory_gaps(*, project_id, object_id, min_gap=2, limit=20):
    _integer(project_id, "project_id", 1)
    _integer(object_id, "object_id", 0)
    validate_project_context(project_id, object_id)
    limit = _limit(limit, maximum=100)
    if min_gap < 2:
        raise ValidationError({"min_gap": "min_gap must be at least 2."})
    return TrajectoryGapService.find(project_id=project_id, object_id=object_id, min_gap=min_gap, limit=limit)


def find_project_trajectory_gaps(*, project_id, min_gap=2, limit=20):
    _integer(project_id, "project_id", 1)
    validate_project_context(project_id)
    limit = _limit(limit, maximum=100)
    if min_gap < 2:
        raise ValidationError({"min_gap": "min_gap must be at least 2."})
    return ProjectTrajectoryGapService.find(project_id=project_id, min_gap=min_gap, limit=limit)


def get_trajectory_lengths(*, project_id, ordering="length_desc", min_length=None, max_length=None, limit=20):
    _integer(project_id, "project_id", 1)
    validate_project_context(project_id)
    if ordering not in (TrajectoryLengthService.ORDER_LONGEST_FIRST, TrajectoryLengthService.ORDER_SHORTEST_FIRST):
        raise ValidationError({"ordering": "Unsupported ordering."})
    if min_length is not None and min_length < 1:
        raise ValidationError({"min_length": "min_length must be at least 1."})
    if max_length is not None and max_length < 1:
        raise ValidationError({"max_length": "max_length must be at least 1."})
    if min_length is not None and max_length is not None and min_length > max_length:
        raise ValidationError({"max_length": "max_length must be >= min_length."})
    limit = _limit(limit, maximum=100)
    result = TrajectoryLengthService.list(
        project_id=project_id, ordering=ordering, min_length=min_length, max_length=max_length
    )
    trajectories = result.get("trajectories", [])
    result["trajectories"] = trajectories[:limit]
    result["returned_count"] = min(len(trajectories), limit)
    result["truncated"] = len(trajectories) > limit
    return result


def get_next_link_candidates(*, project_id, object_id, frame_window=5, max_distance=100, limit=20):
    _integer(project_id, "project_id", 1)
    _integer(object_id, "object_id", 0)
    validate_project_context(project_id, object_id)
    if frame_window < 1 or frame_window > 100:
        raise ValidationError({"frame_window": "frame_window must be between 1 and 100."})
    if max_distance < 0 or max_distance > 10000:
        raise ValidationError({"max_distance": "max_distance must be between 0 and 10000."})
    limit = _limit(limit, maximum=100)
    try:
        return NextLinkCandidateService.find(
            project_id=project_id,
            object_id=object_id,
            frame_window=frame_window,
            max_distance=max_distance,
            limit=limit,
        )
    except (TypeError, KeyError, AttributeError) as error:
        raise ValidationError({"object_id": "No usable source trajectory was found."}) from error


def get_trajectory_clip_suggestions(*, project_id, object_id, start_frame=None, end_frame=None, limit=5):
    _integer(project_id, "project_id", 1)
    _integer(object_id, "object_id", 0)
    validate_project_context(project_id, object_id)
    limit = _limit(limit, default=5, maximum=20)
    data = {"object_id": object_id, "limit": limit}
    if start_frame is not None:
        data["start_frame"] = start_frame
    if end_frame is not None:
        data["end_frame"] = end_frame
    serializer = TrajectoryClipSuggestionRequestSerializer(data=data, context={"project_id": project_id})
    serializer.is_valid(raise_exception=True)
    return TrajectoryClipSuggestionService().suggest(project_id=project_id, **serializer.validated_data)


def get_trajectory_info(*, project_id, object_id, frame):
    _integer(project_id, "project_id", 1)
    _integer(object_id, "object_id", 0)
    _integer(frame, "frame", 0)
    validate_project_context(project_id, object_id)
    serializer = ObjectTrackDetailsSerializer(
        data={"object_id": object_id, "frame": frame}, context={"project_id": project_id}
    )
    serializer.is_valid(raise_exception=True)
    return serializer.get_object_data()


def get_frame_info(*, project_id, frame, object_id=None, limit=20):
    _integer(project_id, "project_id", 1)
    _integer(frame, "frame", 0)
    if object_id is not None:
        _integer(object_id, "object_id", 0)
    validate_project_context(project_id, object_id)
    if frame < 0:
        raise ValidationError({"frame": "frame must be non-negative."})
    limit = _limit(limit)
    result = FrameInfoService.fetch(video_id=project_id, frame_no=frame)
    if object_id is not None:
        result["objects"] = [row for row in result.get("objects", []) if row.get("object_id") == object_id]
    result["objects"] = result.get("objects", [])[:limit]
    result["project_id"] = project_id
    return result


def get_frame_objects(*, project_id, start_frame, end_frame, object_id=None, limit=20):
    _integer(project_id, "project_id", 1)
    if object_id is not None:
        _integer(object_id, "object_id", 0)
    validate_project_context(project_id, object_id)
    start_frame, end_frame = _frame_range(start_frame, end_frame)
    limit = _limit(limit)
    objects = FrameObjectRangeService.fetch(project_id, start_frame, end_frame)
    if object_id is not None:
        objects = [row for row in objects if row.get("object_id") == object_id]
    return {
        "project_id": project_id,
        "start_frame": start_frame,
        "end_frame": end_frame,
        "total_count": len(objects),
        "returned_count": min(len(objects), limit),
        "truncated": len(objects) > limit,
        "objects": objects[:limit],
    }
