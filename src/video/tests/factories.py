"""Factory-boy builders and programmatic HDF5/.trk fixtures for video tests."""

from pathlib import Path

import factory
import h5py
import numpy as np

from src.video.models import (
    ActivityLog,
    FrameConfusion,
    FrameObject,
    ObjectLinkingSuggestion,
    ObjectTrack,
    OperationSnapshot,
    Project,
    VideoFrame,
)
from src.video.TrkFile import Trk


class ProjectFactory(factory.django.DjangoModelFactory):
    class Meta:
        model = Project

    project_name = factory.Sequence(lambda n: f"Project {n}")
    video_name = factory.Sequence(lambda n: f"video_{n}.mp4")
    trk_file_name = factory.Sequence(lambda n: f"track_{n}.trk")
    fps = 30.0
    width = 640
    height = 480
    duration = 5.0
    total_frames = 150
    status = "Completed"
    project_status = "completed"
    confusion_status = "COMPLETED"
    skeleton_graph = factory.LazyFunction(list)


class VideoFrameFactory(factory.django.DjangoModelFactory):
    class Meta:
        model = VideoFrame

    project_id = factory.SubFactory(ProjectFactory)
    frame_no = factory.Sequence(lambda n: n)


class FrameObjectFactory(factory.django.DjangoModelFactory):
    class Meta:
        model = FrameObject

    frame = factory.SubFactory(VideoFrameFactory)
    object_id = 1
    coordinates = factory.LazyFunction(lambda: [[10.0, 20.0], [30.0, 40.0]])
    confidence = factory.LazyFunction(lambda: [0.95, 0.90])
    tag = factory.LazyFunction(lambda: [False])
    timestamp = 0.0
    is_active = True
    is_interpolated = False


class ObjectTrackFactory(factory.django.DjangoModelFactory):
    class Meta:
        model = ObjectTrack

    project_id = factory.SubFactory(ProjectFactory)
    object_id = 1
    start_frame = 0
    end_frame = 5
    object_status = 1
    operation_note = None


class ActivityLogFactory(factory.django.DjangoModelFactory):
    class Meta:
        model = ActivityLog

    project_id = factory.SubFactory(ProjectFactory)
    objects_data = factory.LazyFunction(dict)
    operation = "link"
    is_applied = True


class OperationSnapshotFactory(factory.django.DjangoModelFactory):
    class Meta:
        model = OperationSnapshot

    activity = factory.SubFactory(ActivityLogFactory)
    before_state = factory.LazyFunction(dict)
    after_state = factory.LazyFunction(dict)


class FrameConfusionFactory(factory.django.DjangoModelFactory):
    class Meta:
        model = FrameConfusion

    project = factory.SubFactory(ProjectFactory)
    frame_no = 0
    next_frame_no = 1
    current_object_id = 1
    best_match_object_id = 1
    second_match_object_id = 2
    uncertainty = 0.5
    is_forward = True
    best_match_cost = 1.0
    second_match_cost = 2.0
    nearby_object_count = 1
    confusion_score = 0.8
    is_crowded = False
    nearby_object_ids = factory.LazyFunction(list)
    event_type = "NORMAL"


class ObjectLinkingSuggestionFactory(factory.django.DjangoModelFactory):
    class Meta:
        model = ObjectLinkingSuggestion

    project = factory.SubFactory(ProjectFactory)
    source_track = factory.SubFactory(ObjectTrackFactory)
    target_track = factory.SubFactory(ObjectTrackFactory, object_id=2, start_frame=6, end_frame=10)
    source_end_frame = 5
    target_start_frame = 6
    distance = 5.0
    match_score = 0.9
    is_best_match = True
    rank = 1


def create_project_frames(project: Project, count: int, start: int = 0) -> dict[int, VideoFrame]:
    """Create contiguous VideoFrame rows for a project and return {frame_no: VideoFrame}."""
    return {
        frame_no: VideoFrameFactory(project_id=project, frame_no=frame_no)
        for frame_no in range(start, start + count)
    }


def make_tracklet_trk(
    path: str | Path,
    *,
    n_frames: int = 6,
    n_targets: int = 2,
    n_landmarks: int = 2,
) -> Path:
    """Write a minimal valid Tracklet (sparse) .trk file consumable by Trk and TrkBuilderExportService."""
    dest = Path(path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    p = np.zeros((n_landmarks, 2, n_frames, n_targets), dtype=np.float32)
    for t in range(n_targets):
        for f in range(n_frames):
            for l in range(n_landmarks):
                p[l, 0, f, t] = 10.0 * (t + 1) + f + l
                p[l, 1, f, t] = 20.0 * (t + 1) + f + l
    trk = Trk(p=p)
    trk.pTrkiTgt = np.arange(n_targets, dtype=np.int32)
    trk.convert2sparse()
    trk.save(str(dest), saveformat="tracklet")
    return dest


def make_dense_trk(
    path: str | Path,
    *,
    n_frames: int = 5,
    n_targets: int = 2,
    n_landmarks: int = 1,
) -> Path:
    """Write a valid dense (non-sparse) .trk file via Trk."""
    dest = Path(path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    p = np.ones((n_landmarks, 2, n_frames, n_targets), dtype=np.float32) * 15.0
    trk = Trk(p=p)
    trk.pTrkiTgt = np.arange(n_targets, dtype=np.int32)
    trk.save(str(dest))
    return dest


def make_empty_valid_trk(path: str | Path) -> Path:
    """Write a structurally valid .trk file with all-NaN detections."""
    dest = Path(path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    p = np.full((1, 2, 3, 1), np.nan, dtype=np.float32)
    trk = Trk(p=p)
    trk.pTrkiTgt = np.arange(1, dtype=np.int32)
    trk.save(str(dest))
    return dest


def make_malformed_trk(path: str | Path) -> Path:
    """Write an invalid/corrupted HDF5 file for negative validation tests."""
    dest = Path(path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    with h5py.File(dest, "w") as handle:
        handle.create_dataset("unrelated", data=np.array([1, 2, 3]))
    return dest
