import threading
from pathlib import Path

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connections
from django.test import TransactionTestCase
from rest_framework.test import APIRequestFactory

from src.video.models import FrameObject, ObjectTrack, Project
from src.video.services.confusion_store_service import ConfusionStoreService
from src.video.services.link_object_service import LinkObjectService
from src.video.services.object_linking_suggestion_service import ObjectLinkingService
from src.video.services.project_deletion_service import ProjectDeletionService
from src.video.services.project_upload_service import ProjectUploadService
from src.video.services.trk_export_service_v2 import TrkBuilderExportService
from src.video.services.trk_validation_service import TrkValidationService
from src.video.TrkFile import Trk
from src.video.tests.factories import (
    FrameObjectFactory,
    ObjectTrackFactory,
    ProjectFactory,
    create_project_frames,
    make_dense_trk,
    make_empty_valid_trk,
    make_malformed_trk,
    make_tracklet_trk,
)


def test_trk_validation_accepts_tracklet_and_dense_and_rejects_malformed(tmp_path):
    tracklet_path = make_tracklet_trk(tmp_path / "valid_tracklet.trk", n_frames=5, n_targets=2)
    trk = TrkValidationService.load_and_validate(str(tracklet_path))
    assert trk.ntargets == 2

    dense_path = make_dense_trk(tmp_path / "valid_dense.trk", n_frames=4, n_targets=2)
    dense_trk = TrkValidationService.load_and_validate(str(dense_path))
    assert dense_trk.ntargets == 2

    empty_path = make_empty_valid_trk(tmp_path / "empty.trk")
    assert TrkValidationService.load_and_validate(str(empty_path)) is not None

    bad_path = make_malformed_trk(tmp_path / "bad.trk")
    with pytest.raises(Exception):
        TrkValidationService.load_and_validate(str(bad_path))


@pytest.mark.django_db
def test_trk_builder_export_reconstructs_valid_tracklet_file(tmp_media_root):
    trk_dir = tmp_media_root / "track_folder"
    trk_name = "source.trk"
    make_tracklet_trk(trk_dir / trk_name, n_frames=4, n_targets=1, n_landmarks=2)

    project = ProjectFactory(trk_file_name=trk_name, total_frames=4, skeleton_graph=[[0, 1]])
    frames = create_project_frames(project, 4)
    ObjectTrackFactory(project_id=project, object_id=1, start_frame=0, end_frame=3)
    for f in range(4):
        FrameObjectFactory(
            frame=frames[f],
            object_id=1,
            coordinates=[[100.0 + f, 200.0 + f], [110.0 + f, 210.0 + f]],
            confidence=[0.9, 0.8],
        )

    export_result = TrkBuilderExportService.export(project.project_id)
    export_path = export_result["trk_path"]
    assert Path(export_path).exists()
    assert export_result["trk_version"] == 1

    exported_trk = Trk(export_path)
    target1_data = exported_trk.gettarget(1)
    assert exported_trk.ntargets >= 2
    assert float(target1_data[0, 0, 0].item()) == 100.0
    assert float(target1_data[0, 1, 3].item()) == 203.0


@pytest.mark.django_db
def test_project_deletion_service_removes_media_and_db_record(tmp_media_root):
    video_dir = tmp_media_root / "video_folder"
    trk_dir = tmp_media_root / "track_folder"
    video_dir.mkdir(parents=True, exist_ok=True)
    trk_dir.mkdir(parents=True, exist_ok=True)

    (video_dir / "clip.mp4").write_bytes(b"video-bytes")
    (trk_dir / "clip.trk").write_bytes(b"trk-bytes")

    project = ProjectFactory(video_name="clip.mp4", trk_file_name="clip.trk")
    export_dir = tmp_media_root / "trk_exports" / str(project.project_id)
    export_dir.mkdir(parents=True, exist_ok=True)
    (export_dir / "v1.trk").write_bytes(b"exp-bytes")

    deleted, _ = ProjectDeletionService.delete_project(project.project_id)
    assert deleted is True
    assert not Project.objects.filter(project_id=project.project_id).exists()
    assert not (video_dir / "clip.mp4").exists()
    assert not (trk_dir / "clip.trk").exists()
    assert not export_dir.exists()


@pytest.mark.django_db(transaction=True)
def test_project_upload_service_dispatches_background_tasks_on_commit(
    tmp_media_root,
    tmp_path,
    mock_media_subprocess,
    mock_background_executor,
):
    trk_src = make_tracklet_trk(tmp_path / "upload.trk", n_frames=4, n_targets=2, n_landmarks=1)
    video_upload = SimpleUploadedFile("sample.mp4", b"fake-mp4-data", content_type="video/mp4")
    trk_upload = SimpleUploadedFile("upload.trk", trk_src.read_bytes(), content_type="application/octet-stream")

    request = APIRequestFactory().post("/api/v1/videos/project-upload/")
    result = ProjectUploadService.create(
        project_name="Uploaded Project",
        video_file=video_upload,
        tracking_file=trk_upload,
        request=request,
    )

    assert result["rows_inserted"] == 8
    assert Project.objects.filter(project_id=result["project_id"]).exists()
    submitted_fns = [fn for fn, _, _ in mock_background_executor]
    assert ConfusionStoreService.generate in submitted_fns
    assert ObjectLinkingService.generate in submitted_fns


class TestPostgresConcurrency(TransactionTestCase):
    """Real PostgreSQL TransactionTestCase verifying row-level locking under concurrent threads."""

    def test_concurrent_link_operations_serialize_via_project_lock(self):
        project = ProjectFactory()
        frames = create_project_frames(project, 6)
        ObjectTrackFactory(project_id=project, object_id=1, start_frame=0, end_frame=1)
        ObjectTrackFactory(project_id=project, object_id=2, start_frame=2, end_frame=3)
        ObjectTrackFactory(project_id=project, object_id=3, start_frame=4, end_frame=5)
        for obj_id, rng in [(1, (0, 1)), (2, (2, 3)), (3, (4, 5))]:
            for f in range(rng[0], rng[1] + 1):
                FrameObjectFactory(frame=frames[f], object_id=obj_id)

        errors = []
        results = []

        def run_link(target_id, start_f, end_f):
            try:
                res = LinkObjectService.execute(
                    project_id=project.project_id,
                    operation="link",
                    object_1_id=1,
                    object_1_start=0,
                    object_1_end=1,
                    object_2_id=target_id,
                    object_2_start=start_f,
                    object_2_end=end_f,
                )
                results.append(res)
            except Exception as exc:
                errors.append(exc)
            finally:
                connections.close_all()

        t1 = threading.Thread(target=run_link, args=(2, 2, 3))
        t2 = threading.Thread(target=run_link, args=(3, 4, 5))
        t1.start()
        t2.start()
        t1.join(timeout=10)
        t2.join(timeout=10)

        # One thread succeeds linking into track 1; the second either also succeeds cleanly
        # or raises a controlled ValidationError if track 1 bounds changed — never a DB deadlock.
        assert len(results) >= 1
        for err in errors:
            assert "deadlock" not in str(err).lower()
        assert FrameObject.objects.filter(frame__project_id=project, object_id=1, is_active=True).count() >= 4
