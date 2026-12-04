from django.db import connection, transaction

from ..models import (
    FrameObject,
    ObjectTrack,
    Project,
    VideoFrame,
)

from .snapshot_builder import SnapshotBuilder
from .snapshot_logger import SnapshotLogger
from rest_framework.exceptions import ValidationError


class TrajectoryInterpolationService:

    MAX_GAP = 10

    @staticmethod
    def _lock_project(project_id):
        """Acquire a row lock on Project so concurrent interpolations serialize."""
        try:
            return Project.objects.select_for_update().get(project_id=project_id)
        except Project.DoesNotExist:
            raise ValidationError({"project_id": "Invalid project"})

    @staticmethod
    def _has_compatible_coordinates(start_coordinates, end_coordinates):
        """Verify two coordinate arrays can be linearly interpolated point-for-point."""
        if (
            not isinstance(start_coordinates, list)
            or not isinstance(end_coordinates, list)
            or len(start_coordinates) == 0
            or len(start_coordinates) != len(end_coordinates)
        ):
            return False
        for start_point, end_point in zip(start_coordinates, end_coordinates):
            if (
                not isinstance(start_point, (list, tuple))
                or not isinstance(end_point, (list, tuple))
                or len(start_point) != len(end_point)
            ):
                return False
            for s_val, e_val in zip(start_point, end_point):
                if (
                    isinstance(s_val, bool)
                    or isinstance(e_val, bool)
                    or not isinstance(s_val, (int, float))
                    or not isinstance(e_val, (int, float))
                ):
                    return False
        return True

    @classmethod
    def _build_gap_frame_objects(
        cls,
        *,
        object_id,
        source_end_frame,
        target_start_frame,
        source_coordinates,
        target_coordinates,
        confidence,
        tag,
        timestamp,
        frames_by_number,
        existing_frame_ids,
    ):
        """Build interpolated FrameObject instances for one missing frame interval."""
        total_steps = target_start_frame - source_end_frame
        gap_rows = []
        for frame_no in range(source_end_frame + 1, target_start_frame):
            frame_id = frames_by_number.get(frame_no)
            if frame_id is None:
                raise VideoFrame.DoesNotExist(
                    f"VideoFrame matching query does not exist for frame_no={frame_no}."
                )
            if frame_id in existing_frame_ids:
                continue

            step = frame_no - source_end_frame
            coordinates = cls.interpolate_coordinates(
                source_coordinates,
                target_coordinates,
                total_steps,
                step,
            )
            gap_rows.append(
                FrameObject(
                    frame_id=frame_id,
                    object_id=object_id,
                    coordinates=coordinates,
                    confidence=confidence,
                    tag=tag,
                    timestamp=timestamp,
                    is_active=True,
                    is_interpolated=True,
                )
            )
        return gap_rows

    @staticmethod
    def interpolate_coordinates(
        start_coordinates,
        end_coordinates,
        total_steps,
        current_step,
    ):

        if (
            len(start_coordinates)
            !=
            len(end_coordinates)
        ):
            raise ValidationError(
                {
                    "coordinates":
                    "Coordinate count mismatch"
                }
            )

        interpolated = []

        for start_point, end_point in zip(
            start_coordinates,
            end_coordinates,
        ):

            point = []

            for start_value, end_value in zip(
                start_point,
                end_point,
            ):

                value = (
                    start_value
                    +
                    (
                        (
                            end_value
                            -
                            start_value
                        )
                        *
                        current_step
                        /
                        total_steps
                    )
                )

                point.append(
                    round(value, 6)
                )

            interpolated.append(point)

        return interpolated

    @staticmethod
    def _persist_frame_objects(rows_to_create):
        """Bulk-insert FrameObject rows and return created primary keys."""
        if not rows_to_create:
            return []
        if connection.features.can_return_rows_from_bulk_insert:
            FrameObject.objects.bulk_create(
                rows_to_create,
                batch_size=SnapshotBuilder.batch_size(),
            )
            return [row.pk for row in rows_to_create]
        created_ids = []
        for row in rows_to_create:
            row.save(force_insert=True)
            created_ids.append(row.pk)
        return created_ids

    @classmethod
    @transaction.atomic
    def interpolate(
        cls,
        *,
        project_id,
        source_object_id=None,
        source_end_frame=None,
        target_object_id=None,
        target_start_frame=None,
        object_id=None,
        start_frame=None,
        end_frame=None,
        update_track=True,
    ):
        cls._lock_project(project_id)

        if (
            object_id is not None
            and start_frame is not None
            and end_frame is not None
        ):

            rows = (
                FrameObject.objects
                .filter(
                    frame__project_id_id=project_id,
                    object_id=object_id,
                    is_active=True,
                    frame__frame_no__gte=start_frame,
                    frame__frame_no__lte=end_frame,
                )
                .select_related("frame")
                .order_by("frame__frame_no")
            )
            gaps = []

            previous_row = None

            for row in rows:

                if (
                    previous_row
                    and
                    row.frame.frame_no
                    - previous_row.frame.frame_no
                    > 1
                ):

                    gaps.append(
                        (
                            previous_row.frame.frame_no,
                            row.frame.frame_no,
                        )
                    )

                previous_row = row
            if not gaps:

                return {
                    "interpolation_required": False,
                    "message": "No missing frames found in range",
                    "frames_created": 0,
                }

            results = []

            for source_frame, target_frame in gaps:

                result = cls.interpolate(
                    project_id=project_id,
                    source_object_id=object_id,
                    source_end_frame=source_frame,
                    target_object_id=object_id,
                    target_start_frame=target_frame,
                    update_track=False,
                )

                results.append(result)

            return {
                "object_id": object_id,
                "gaps_found": len(gaps),
                "results": results,
            }
        
        gap = (
            target_start_frame
            -
            source_end_frame
            -
            1
        )

        if gap <= 0:
            raise ValidationError(
                {
                    "gap": "No missing frames found"
                }
            )

        # if gap > cls.MAX_GAP:
        #     raise ValueError(
        #         f"Gap exceeds {cls.MAX_GAP}"
        #     )

        source_row = (
            FrameObject.objects
            .select_related("frame")
            .get(
                frame__project_id_id=project_id,
                frame__frame_no=source_end_frame,
                object_id=source_object_id,
                is_active=True,
            )
        )

        target_row = (
            FrameObject.objects
            .select_related("frame")
            .get(
                frame__project_id_id=project_id,
                frame__frame_no=target_start_frame,
                object_id=target_object_id,
                is_active=True,
            )
        )

        # before_qs = FrameObject.objects.none()

        created_frame_ids = []
        source_track = ObjectTrack.objects.get(
            project_id_id=project_id,
            object_id=source_object_id,
        )
        # print(
        #     "[INTERPOLATE] DB Track BEFORE update:",
        #     {
        #         "track_id": source_track.track_id,
        #         "start_frame": source_track.start_frame,
        #         "end_frame": source_track.end_frame,
        #     }
        # )
        # =====================================
        # FREEZE BEFORE TRACK SNAPSHOT
        # =====================================

        before_track_snapshot = SnapshotBuilder.capture((
            ObjectTrack.objects.filter(track_id=source_track.track_id),
            ("track_id", "end_frame"),
        ))
        total_steps = (
            target_start_frame
            -
            source_end_frame
        )

        frame_numbers = range(source_end_frame + 1, target_start_frame)
        frames_by_number = dict(
            VideoFrame.objects.filter(
                project_id_id=project_id,
                frame_no__in=frame_numbers,
            ).values_list("frame_no", "id")
        )
        existing_frame_ids = set(
            FrameObject.objects.filter(
                frame_id__in=list(frames_by_number.values()),
                object_id=source_object_id,
                is_active=True,
            ).values_list("frame_id", flat=True)
        )
        rows_to_create = cls._build_gap_frame_objects(
            object_id=source_object_id,
            source_end_frame=source_end_frame,
            target_start_frame=target_start_frame,
            source_coordinates=source_row.coordinates,
            target_coordinates=target_row.coordinates,
            confidence=source_row.confidence,
            tag=source_row.tag,
            timestamp=source_row.timestamp,
            frames_by_number=frames_by_number,
            existing_frame_ids=existing_frame_ids,
        )

        created_frame_ids = cls._persist_frame_objects(rows_to_create)

        # =====================================
        # UPDATE TRACK
        # =====================================
        if update_track:

            if source_object_id == target_object_id:

                target_track = source_track

                source_track.end_frame = (
                    target_track.end_frame
                )

            else:

                source_track.end_frame = (
                    target_start_frame - 1
                )

            source_track.save(
                update_fields=["end_frame"]
            )        
        
        # print(
        #     "[INTERPOLATE] DB Track AFTER update:",
        #     {
        #         "track_id": db_track.track_id,
        #         "start_frame": db_track.start_frame,
        #           "end_frame": db_track.end_frame,
        # =====================================
        # FREEZE AFTER TRACK SNAPSHOT
        # =====================================

        after_track_snapshot = SnapshotBuilder.capture((
            ObjectTrack.objects.filter(track_id=source_track.track_id),
            ("track_id", "end_frame"),
        ))
        # print(
        #     "[INTERPOLATE] AFTER SNAPSHOT=%s",
        #     after_track_snapshot,
        # )
        # =====================================
        # FRAMEOBJECT SNAPSHOT
        # =====================================

        after_qs = FrameObject.objects.filter(
            pk__in=created_frame_ids
        )

        frame_snapshot = SnapshotBuilder.build(
            before_qs_map={},
            after_qs_map={
                "FrameObject": after_qs,
            },
        )

        # =====================================
        # OBJECTTRACK SNAPSHOT
        # =====================================



        before_state = {
            "ObjectTrack": {
                "created": [],
                "deleted": [],
                "updated": before_track_snapshot,
            }
        }

        after_state = {
            "FrameObject": frame_snapshot["FrameObject"],
            "ObjectTrack": {
                "created": [],
                "deleted": [],
                "updated": after_track_snapshot,
            },
        }

        # =====================================
        # AUDIT LOG
        # =====================================
        # print(
        #     "[INTERPOLATE] BEFORE_STATE=%s",
        #     before_state,
        # )

        # print(
        #     "[INTERPOLATE] AFTER_STATE=%s",
        #     after_state,
        # )

        SnapshotLogger.log(
            project_id=project_id,
            operation="interpolate",
            before_state=before_state,
            after_state=after_state,
            objects_data={
                "source_object_id": source_object_id,
                "source_end_frame": source_end_frame,
                "target_object_id": target_object_id,
                "target_start_frame": target_start_frame,
            },
        )
        return { "source_object_id": source_object_id, "target_object_id": target_object_id, "frames_created": len(created_frame_ids), "updated_end_frame": source_track.end_frame, }

    @staticmethod
    def _build_created_frame_snapshot(created_frame_ids):
        """Capture created FrameObject rows in bounded PK batches for undo/redo."""
        batch_size = SnapshotBuilder.batch_size()
        created_rows = []
        for offset in range(0, len(created_frame_ids), batch_size):
            batch_ids = created_frame_ids[offset:offset + batch_size]
            created_rows.extend(
                FrameObject.objects.filter(pk__in=batch_ids).order_by("pk").values()
            )
        return {
            "deleted": [],
            "created": created_rows,
            "updated": [],
        }

    @classmethod
    @transaction.atomic
    def interpolate_all(cls, *, project_id, object_ids=None):
        """Fill missing internal frame gaps across active project trajectories in bulk."""
        cls._lock_project(project_id)

        tracks_qs = ObjectTrack.objects.select_for_update().filter(
            project_id_id=project_id,
            object_status=1,
        )
        if object_ids is not None:
            unique_object_ids = list(dict.fromkeys(object_ids))
            tracks_qs = tracks_qs.filter(object_id__in=unique_object_ids)

        active_tracks = list(tracks_qs.order_by("object_id", "start_frame"))
        total_trajectories_found = len(active_tracks)

        if total_trajectories_found == 0:
            return {
                "total_trajectories_found": 0,
                "total_trajectories_processed": 0,
                "total_trajectories_modified": 0,
                "total_gaps_filled": 0,
                "total_frames_created": 0,
                "skipped": [],
                "success": True,
            }

        target_object_ids = list(dict.fromkeys(track.object_id for track in active_tracks))
        frames_by_number = dict(
            VideoFrame.objects.filter(project_id_id=project_id).values_list("frame_no", "id")
        )

        frame_rows = (
            FrameObject.objects.filter(
                frame__project_id_id=project_id,
                object_id__in=target_object_ids,
                is_active=True,
            )
            .order_by("object_id", "frame__frame_no", "id")
            .values_list(
                "object_id",
                "frame__frame_no",
                "frame_id",
                "coordinates",
                "confidence",
                "tag",
                "timestamp",
            )
        )

        rows_by_object = {}
        existing_frame_ids_by_object = {}
        for row in frame_rows:
            obj_id, frame_no, frame_id = row[0], row[1], row[2]
            existing_frame_ids_by_object.setdefault(obj_id, set()).add(frame_id)
            obj_rows = rows_by_object.setdefault(obj_id, [])
            # Keep the first active row per frame_no if duplicate rows exist.
            if not obj_rows or obj_rows[-1][1] != frame_no:
                obj_rows.append(row)

        rows_to_create = []
        skipped = []
        modified_objects_by_id = {}
        total_gaps_filled = 0

        for track in active_tracks:
            if track.end_frame - track.start_frame <= 1:
                continue

            track_rows = [
                row for row in rows_by_object.get(track.object_id, [])
                if track.start_frame <= row[1] <= track.end_frame
            ]
            if len(track_rows) < 2:
                continue

            existing_ids = existing_frame_ids_by_object.setdefault(track.object_id, set())

            for prev_row, curr_row in zip(track_rows, track_rows[1:]):
                prev_frame = prev_row[1]
                curr_frame = curr_row[1]
                if curr_frame - prev_frame <= 1:
                    continue

                prev_coords, curr_coords = prev_row[3], curr_row[3]
                if not cls._has_compatible_coordinates(prev_coords, curr_coords):
                    skipped.append({
                        "object_id": track.object_id,
                        "start_frame": prev_frame,
                        "end_frame": curr_frame,
                        "reason": "coordinate_mismatch",
                    })
                    continue

                if any(
                    frame_no not in frames_by_number
                    for frame_no in range(prev_frame + 1, curr_frame)
                ):
                    skipped.append({
                        "object_id": track.object_id,
                        "start_frame": prev_frame,
                        "end_frame": curr_frame,
                        "reason": "missing_video_frame",
                    })
                    continue

                gap_rows = cls._build_gap_frame_objects(
                    object_id=track.object_id,
                    source_end_frame=prev_frame,
                    target_start_frame=curr_frame,
                    source_coordinates=prev_coords,
                    target_coordinates=curr_coords,
                    confidence=prev_row[4],
                    tag=prev_row[5],
                    timestamp=prev_row[6],
                    frames_by_number=frames_by_number,
                    existing_frame_ids=existing_ids,
                )
                if not gap_rows:
                    continue

                rows_to_create.extend(gap_rows)
                existing_ids.update(row.frame_id for row in gap_rows)
                obj_summary = modified_objects_by_id.get(track.object_id)
                if obj_summary is None:
                    obj_summary = {
                        "object_id": track.object_id,
                        "start_frame": track.start_frame,
                        "end_frame": track.end_frame,
                        "gaps_filled": 0,
                        "frames_created": 0,
                    }
                    modified_objects_by_id[track.object_id] = obj_summary
                else:
                    obj_summary["start_frame"] = min(obj_summary["start_frame"], track.start_frame)
                    obj_summary["end_frame"] = max(obj_summary["end_frame"], track.end_frame)
                obj_summary["gaps_filled"] += 1
                obj_summary["frames_created"] += len(gap_rows)
                total_gaps_filled += 1

        created_frame_ids = cls._persist_frame_objects(rows_to_create)
        modified_object_ids = sorted(modified_objects_by_id)
        modified_objects = [modified_objects_by_id[obj_id] for obj_id in modified_object_ids]

        if created_frame_ids:
            frame_snapshot = cls._build_created_frame_snapshot(created_frame_ids)
            before_state = {
                "ObjectTrack": {
                    "created": [],
                    "deleted": [],
                    "updated": [],
                }
            }
            after_state = {
                "FrameObject": frame_snapshot,
                "ObjectTrack": {
                    "created": [],
                    "deleted": [],
                    "updated": [],
                },
            }
            SnapshotLogger.log(
                project_id=project_id,
                operation="interpolate_all",
                before_state=before_state,
                after_state=after_state,
                objects_data={
                    "mode": "all_trajectories",
                    "object_ids": modified_object_ids,
                    "objects": modified_objects,
                    "total_trajectories_found": total_trajectories_found,
                    "total_trajectories_modified": len(modified_object_ids),
                    "total_gaps_filled": total_gaps_filled,
                    "total_frames_created": len(created_frame_ids),
                },
            )

        return {
            "total_trajectories_found": total_trajectories_found,
            "total_trajectories_processed": total_trajectories_found,
            "total_trajectories_modified": len(modified_object_ids),
            "total_gaps_filled": total_gaps_filled,
            "total_frames_created": len(created_frame_ids),
            "skipped": skipped,
            "success": True,
        }
