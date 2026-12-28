from collections import defaultdict

from ..models import FrameObject
from .trajectory_gap_service import TrajectoryGapService


class ProjectTrajectoryGapService:
    """Find trajectory gaps for every active object in one project."""

    @classmethod
    def find(cls, *, project_id, min_gap=TrajectoryGapService.DEFAULT_MIN_GAP, limit=20):
        rows = FrameObject.objects.filter(
            frame__project_id_id=project_id,
            is_active=True,
        ).order_by("object_id", "frame__frame_no").values_list(
            "object_id", "frame__frame_no"
        ).distinct()
        frames_by_object = defaultdict(list)
        for object_id, frame_no in rows.iterator(chunk_size=2000):
            frames_by_object[object_id].append(frame_no)

        results = []
        for object_id, frame_numbers in frames_by_object.items():
            gaps = [
                {"start_frame": start, "end_frame": end, "gap": end - start}
                for start, end in zip(frame_numbers, frame_numbers[1:])
                if end - start >= min_gap
            ]
            gaps.sort(key=lambda item: (-item["gap"], item["start_frame"]))
            if gaps:
                results.append({
                    "object_id": object_id,
                    "total_missing_frames": sum(item["gap"] - 1 for item in gaps),
                    "largest_gap": gaps[0],
                    "gaps": gaps,
                })

        results.sort(key=lambda item: (-item["largest_gap"]["gap"], item["object_id"]))
        return {
            "project_id": project_id,
            "total_objects": len(frames_by_object),
            "objects_checked": len(frames_by_object),
            "objects_with_gaps": len(results),
            "returned_count": min(len(results), limit),
            "truncated": len(results) > limit,
            "objects": results[:limit],
        }
