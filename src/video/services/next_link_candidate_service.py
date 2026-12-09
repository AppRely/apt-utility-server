import math

from django.db.models import Min

from ..models import FrameObject


class NextLinkCandidateService:
    DEFAULT_FRAME_WINDOW = 5
    DEFAULT_MAX_DISTANCE = 100
    DEFAULT_LIMIT = 20

    @classmethod
    def find(cls, *, project_id, object_id, frame_window=DEFAULT_FRAME_WINDOW,
             max_distance=DEFAULT_MAX_DISTANCE, limit=DEFAULT_LIMIT):
        source = FrameObject.objects.filter(
            frame__project_id_id=project_id, object_id=object_id, is_active=True,
        ).order_by("-frame__frame_no").values("frame__frame_no", "coordinates").first()
        source_frame = source["frame__frame_no"]
        source_coordinate = cls._point(source["coordinates"])
        candidates = []
        candidate_starts = (
            FrameObject.objects.filter(
                frame__project_id_id=project_id,
                is_active=True,
            )
            .exclude(object_id=object_id)
            .values("object_id")
            .annotate(start_frame=Min("frame__frame_no"))
            .filter(
                start_frame__gt=source_frame,
                start_frame__lte=source_frame + frame_window,
            )
        )
        start_by_object = {
            row["object_id"]: row["start_frame"] for row in candidate_starts
        }
        if not start_by_object:
            return {
                "project_id": project_id,
                "source_object_id": object_id,
                "source_end_frame": source_frame,
                "source_end_coordinate": source_coordinate,
                "candidates": [],
            }

        rows = FrameObject.objects.filter(
            frame__project_id_id=project_id,
            is_active=True,
            object_id__in=start_by_object,
            frame__frame_no__in=start_by_object.values(),
        ).order_by("frame__frame_no", "object_id").values(
            "object_id", "frame__frame_no", "coordinates"
        )
        seen_objects = set()
        for row in rows:
            if row["object_id"] in seen_objects or row["frame__frame_no"] != start_by_object[row["object_id"]]:
                continue
            seen_objects.add(row["object_id"])
            point = cls._point(row["coordinates"])
            if source_coordinate is None or point is None:
                continue
            distance = math.dist(source_coordinate, point)
            if distance <= max_distance:
                candidates.append({
                    "object_id": row["object_id"],
                    "start_frame": row["frame__frame_no"],
                    "start_coordinate": point,
                    "coordinate_distance": distance,
                })
        candidates.sort(key=lambda item: (item["start_frame"], item["coordinate_distance"]))
        return {
            "project_id": project_id,
            "source_object_id": object_id,
            "source_end_frame": source_frame,
            "source_end_coordinate": source_coordinate,
            "candidates": candidates[:limit],
        }

    @staticmethod
    def _point(coordinates):
        if isinstance(coordinates, list) and coordinates and isinstance(coordinates[0], (list, tuple)):
            point = coordinates[0]
            if len(point) >= 2:
                return [point[0], point[1]]
        return None
