import logging
import os
import tempfile
import time

from django.utils import timezone

from src.ai_assistant.context.project_context import validate_project_context
from src.ai_assistant.models import WriteExecution
from src.ai_assistant.tools.code_tools import (
    _text_sha256,
    validate_existing_update_target,
)
from src.ai_assistant.tools.data_service_adapters import get_unique_ids
from src.ai_assistant.write.confirmation_state import ConfirmationState, ConfirmationStateError
from src.ai_assistant.write.interpolation_adapter import verify_selected_interpolation_result
from src.video.models import ObjectTrack
from src.video.services.link_object_service import LinkObjectService
from src.video.services.project_trajectory_gap_service import ProjectTrajectoryGapService
from src.video.services.trajectory_gap_service import TrajectoryGapService
from src.video.services.trajectory_interpolation_service import TrajectoryInterpolationService

logger = logging.getLogger(__name__)
SUPPORTED_OPERATIONS = {"link", "overlap", "bulk_link", "interpolation", "code_update"}


class WriteExecutionError(RuntimeError):
    pass


def _durable_status_response(confirmation_id):
    """Read durable status without creating or changing Redis state."""
    try:
        execution = WriteExecution.objects.get(execution_id=confirmation_id)
    except WriteExecution.DoesNotExist:
        return None
    except Exception:
        logger.exception("Unable to read durable AI write execution status")
        return {
            "success": False,
            "status": "UNAVAILABLE",
            "confirmation_id": confirmation_id,
            "message": "Execution status is temporarily unavailable.",
        }
    if execution.status == WriteExecution.PENDING:
        status, message = "UNAVAILABLE", "Confirmation is expired or unavailable."
    elif execution.status == WriteExecution.CLAIMED:
        status, message = "RECONCILIATION_REQUIRED", "The operation is already claimed and requires reconciliation."
    else:
        status, message = execution.status, f"The operation is already {execution.status.lower()}."
    return {"success": False, "status": status, "confirmation_id": confirmation_id, "message": message}


def _verify_link(payload, result):
    project_id = payload["project_id"]
    survivor = payload.get("preferred_object") if payload.get("operation") == "overlap" else payload.get("object_1_id")
    if survivor is None:
        survivor = payload.get("objects", [{}])[0].get("object_id")
    data = get_unique_ids(project_id=project_id, object_id=survivor)
    objects = data.get("objects", [])
    track = ObjectTrack.objects.filter(
        project_id_id=project_id,
        object_id=survivor,
        object_status=1,
    ).first()
    expected_ranges = []
    if payload.get("operation") == "bulk_link":
        expected_ranges = [(item["start_frame"], item["end_frame"]) for item in payload["objects"]]
        absorbed_ids = [item["object_id"] for item in payload["objects"] if item["object_id"] != survivor]
    else:
        expected_ranges = [
            (payload["object_1_start"], payload["object_1_end"]),
            (payload["object_2_start"], payload["object_2_end"]),
        ]
        absorbed_ids = [
            object_id for object_id in (payload["object_1_id"], payload["object_2_id"]) if object_id != survivor
        ]
    expected_start = min(item[0] for item in expected_ranges)
    expected_end = max(item[1] for item in expected_ranges)
    absorbed_active = list(
        ObjectTrack.objects.filter(
            project_id_id=project_id,
            object_id__in=absorbed_ids,
            object_status=1,
        ).values_list("object_id", flat=True)
    )
    if payload.get("operation") == "overlap":
        winner = result.get("winner_object", {}) if isinstance(result, dict) else {}
        loser = result.get("loser_object", {}) if isinstance(result, dict) else {}
        overlap_specific = (
            winner.get("object_id") == survivor
            and loser.get("object_id") in absorbed_ids
            and loser.get("object_status") == 0
        )
    else:
        overlap_specific = True
    verified = (
        len(objects) == 1
        and track is not None
        and track.start_frame <= expected_start
        and track.end_frame >= expected_end
        and not absorbed_active
        and overlap_specific
    )
    return {
        "verified": verified,
        "surviving_object_id": survivor,
        "expected_frame_range": {"start_frame": expected_start, "end_frame": expected_end},
        "actual_frame_range": ({"start_frame": track.start_frame, "end_frame": track.end_frame} if track else None),
        "absorbed_active_object_ids": absorbed_active,
        "objects": objects,
        "service_result": result,
    }


def _verify_interpolation(payload, result):
    project_id = payload["project_id"]
    object_ids = payload.get("object_ids")
    if object_ids:
        requested = set(object_ids)
        evidence = verify_selected_interpolation_result(
            requested_object_ids=object_ids,
            result=result,
        )
        processed = set(evidence["processed_object_ids"])
        skipped = set(evidence["skipped_object_ids"])
        if not evidence["verified"]:
            return {
                "verified": False,
                "remaining_gaps": [],
                "missing_object_ids": sorted(requested - processed),
                "skipped_object_ids": sorted(skipped),
                "service_result": result,
            }
        remaining = []
        for object_id in object_ids:
            if not ObjectTrack.objects.filter(project_id_id=project_id, object_id=object_id, object_status=1).exists():
                return {
                    "verified": False,
                    "remaining_gaps": [],
                    "missing_object_ids": [object_id],
                    "service_result": result,
                }
            gaps = TrajectoryGapService.find(project_id=project_id, object_id=object_id)
            if gaps.get("gaps"):
                remaining.append({"object_id": object_id, "gaps": gaps["gaps"]})
    else:
        project_gaps = ProjectTrajectoryGapService.find(project_id=project_id)
        remaining = project_gaps.get("objects", [])
    zero_selected = bool(object_ids) and isinstance(result, dict) and result.get("total_trajectories_found") == 0
    return {"verified": not remaining and not zero_selected, "remaining_gaps": remaining, "service_result": result}


def _execute_and_verify_code_update(payload):
    """Atomically apply a confirmed existing-file update after verifying no concurrent drift."""
    project = payload.get("project")
    relative_path = payload.get("relative_path")
    new_content = payload.get("new_content")
    expected_sha256 = payload.get("expected_sha256")
    if not isinstance(new_content, str) or not new_content.strip():
        raise WriteExecutionError("code_update cannot write empty content.")
    _, target, _ = validate_existing_update_target(project, relative_path)
    current_content = target.read_text(encoding="utf-8", errors="replace")
    if _text_sha256(current_content) != expected_sha256:
        raise WriteExecutionError("Target file changed after preview; please propose the update again.")

    original_mode = target.stat().st_mode & 0o777
    fd, temporary = tempfile.mkstemp(dir=target.parent, prefix=f".{target.name}.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(new_content)
        os.chmod(temporary, original_mode)
        os.replace(temporary, target)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)

    written = target.read_text(encoding="utf-8", errors="replace")
    verified = _text_sha256(written) == _text_sha256(new_content)
    return (
        {"project": project, "relative_path": relative_path, "updated": True},
        {"verified": verified, "relative_path": relative_path},
    )


def execute_confirmed(confirmation_id, *, state=None):
    state = state or ConfirmationState()
    started = time.monotonic()
    logger.info("Confirmed write execution started | confirmation_id=%s", confirmation_id)
    try:
        action = state.claim(confirmation_id)
    except ConfirmationStateError:
        return {
            "success": False,
            "status": "UNAVAILABLE",
            "confirmation_id": confirmation_id,
            "message": "Confirmation state is temporarily unavailable.",
        }
    if action is None:
        return _durable_status_response(confirmation_id) or {
            "success": False,
            "status": "UNAVAILABLE",
            "confirmation_id": confirmation_id,
            "message": "Confirmation is expired, cancelled, consumed, or unavailable.",
        }

    payload = action.get("payload") or {}
    operation = action.get("action_kind")
    execution = None
    try:
        execution, _ = WriteExecution.objects.get_or_create(
            execution_id=confirmation_id,
            defaults={
                "operation_type": operation or "unknown",
                "project_id": payload.get("project_id") or 0,
                "payload": payload,
                "status": WriteExecution.CLAIMED,
                "claimed_at": timezone.now(),
            },
        )
        if execution.status != WriteExecution.PENDING:
            status = (
                execution.status
                if execution.status != WriteExecution.CLAIMED
                else WriteExecution.RECONCILIATION_REQUIRED
            )
            return {
                "success": False,
                "status": status,
                "confirmation_id": confirmation_id,
                "message": "This operation is not eligible for execution.",
            }
        if execution.status == WriteExecution.PENDING:
            execution.status = WriteExecution.CLAIMED
            execution.claimed_at = timezone.now()
            execution.save(update_fields=["status", "claimed_at", "updated_at"])
    except Exception:
        logger.exception("Unable to persist durable AI write execution claim")
        try:
            WriteExecution.objects.filter(execution_id=confirmation_id).update(
                status=WriteExecution.RECONCILIATION_REQUIRED,
                updated_at=timezone.now(),
            )
        except Exception:
            logger.exception("Unable to persist reconciliation state after claim failure")
        return {
            "success": False,
            "status": "UNAVAILABLE",
            "confirmation_id": confirmation_id,
            "message": "Execution state is temporarily unavailable.",
        }
    mutation_started = False
    try:
        if operation not in SUPPORTED_OPERATIONS:
            raise WriteExecutionError("Unsupported confirmed operation.")
        if operation != "code_update":
            validate_project_context(payload.get("project_id"))
        if operation == "interpolation" and payload.get("object_ids"):
            requested = set(payload["object_ids"])
            actual = set(
                ObjectTrack.objects.filter(
                    project_id_id=payload["project_id"],
                    object_id__in=requested,
                    object_status=1,
                ).values_list("object_id", flat=True)
            )
            if actual != requested:
                raise WriteExecutionError("Selected objects are no longer active in this project.")
        if operation in {"link", "overlap", "bulk_link"}:
            logger.info("Link execution started | confirmation_id=%s | operation=%s", confirmation_id, operation)
            result = LinkObjectService.execute(**payload)
            mutation_started = True
            verification = _verify_link(payload, result)
        elif operation == "code_update":
            logger.info("Code update execution started | confirmation_id=%s", confirmation_id)
            result, verification = _execute_and_verify_code_update(payload)
            mutation_started = True
        else:
            logger.info("Interpolation execution started | confirmation_id=%s", confirmation_id)
            result = TrajectoryInterpolationService.interpolate_all(
                project_id=payload["project_id"],
                object_ids=payload.get("object_ids"),
            )
            mutation_started = True
            verification = _verify_interpolation(payload, result)
        if verification["verified"]:
            try:
                execution.status = WriteExecution.COMPLETED
                execution.completed_at = timezone.now()
                execution.save(update_fields=["status", "completed_at", "updated_at"])
            except Exception:
                logger.exception("Unable to persist completed AI write execution")
                try:
                    WriteExecution.objects.filter(execution_id=confirmation_id).update(
                        status=WriteExecution.RECONCILIATION_REQUIRED,
                        updated_at=timezone.now(),
                    )
                except Exception:
                    logger.exception("Unable to persist reconciliation after completion failure")
                return {
                    "success": False,
                    "operation_type": operation,
                    "confirmation_id": confirmation_id,
                    "status": "RECONCILIATION_REQUIRED",
                    "execution_result": result,
                    "verification_result": verification,
                    "message": "The operation may have completed and requires reconciliation.",
                }
            try:
                redis_finished = state.finish(confirmation_id, "COMPLETED")
            except ConfirmationStateError:
                redis_finished = None
                logger.exception("Unable to synchronize completed AI write execution to Redis")
            logger.info(
                "Confirmed operation completed | operation=%s | status=COMPLETED | duration_ms=%s",
                operation,
                round((time.monotonic() - started) * 1000),
            )
            return {
                "success": True,
                "operation_type": operation,
                "confirmation_id": confirmation_id,
                "status": "COMPLETED",
                "execution_result": result,
                "verification_result": verification,
                "redis_synchronized": redis_finished is not None,
                "message": "Operation completed and verified."
                if redis_finished is not None
                else "Operation completed and verified; Redis synchronization is pending.",
            }
        execution.status = WriteExecution.RECONCILIATION_REQUIRED
        execution.completed_at = timezone.now()
        execution.save(update_fields=["status", "completed_at", "updated_at"])
        state.finish(confirmation_id, "FAILED")
        return {
            "success": False,
            "operation_type": operation,
            "confirmation_id": confirmation_id,
            "status": "RECONCILIATION_REQUIRED",
            "execution_result": result,
            "verification_result": verification,
            "message": "The operation requires reconciliation; verification was not conclusive.",
        }
    except Exception:
        logger.exception("Confirmed operation failed | operation=%s", operation)
        try:
            finished = state.finish(confirmation_id, "FAILED")
        except ConfirmationStateError:
            finished = None
            logger.exception("Unable to mark confirmed operation as failed")
        if execution is not None:
            execution.status = WriteExecution.RECONCILIATION_REQUIRED if mutation_started else WriteExecution.FAILED
            execution.completed_at = timezone.now()
            try:
                execution.save(update_fields=["status", "completed_at", "updated_at"])
            except Exception:
                logger.exception("Unable to persist final AI write execution state")
                execution.status = WriteExecution.RECONCILIATION_REQUIRED
        uncertain = mutation_started and finished is None
        return {
            "success": False,
            "operation_type": operation,
            "confirmation_id": confirmation_id,
            "status": "RECONCILIATION_REQUIRED" if uncertain else "FAILED",
            "execution_result": None,
            "verification_result": None,
            "message": (
                "The operation outcome is uncertain and requires reconciliation."
                if uncertain
                else "The confirmed operation could not be completed safely."
            ),
        }


def cancel_confirmed(confirmation_id, *, state=None):
    state = state or ConfirmationState()
    action = state.cancel(confirmation_id)
    if action is None:
        return {
            "success": False,
            "status": "UNAVAILABLE",
            "confirmation_id": confirmation_id,
            "message": "Confirmation is expired, consumed, cancelled, or unavailable.",
        }
    return {
        "success": True,
        "operation_type": action.get("action_kind"),
        "confirmation_id": confirmation_id,
        "status": "CANCELLED",
        "message": "The pending operation was cancelled.",
    }
