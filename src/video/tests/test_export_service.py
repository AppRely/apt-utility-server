from pathlib import Path

import pytest

from src.video.TrkFile import Trk
from src.video.services.trk_export_service_v2 import TrkBuilderExportService
from src.video.services.trk_validation_service import TrkValidationService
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


class TestTrkExportAndValidation:
    def test_trk_validation_accepts_tracklet_and_dense_and_rejects_malformed(self, tmp_path):
        tracklet_path = make_tracklet_trk(tmp_path / "valid_tracklet.trk", n_frames=5, n_targets=2)
        trk = TrkValidationService.load_and_validate(str(tracklet_path))
        assert trk.ntargets == 2

        dense_path = make_dense_trk(tmp_path / "valid_dense.trk", n_frames=4, n_targets=2)
        dense_trk = TrkValidationService.load_and_validate(str(dense_path))
        assert dense_trk.ntargets == 2

        empty_path = make_empty_valid_trk(tmp_path / "empty.trk")
        empty_trk = TrkValidationService.load_and_validate(str(empty_path))
        assert empty_trk is not None

        bad_path = make_malformed_trk(tmp_path / "bad.trk")
        with pytest.raises(Exception):
            TrkValidationService.load_and_validate(str(bad_path))

    @pytest.mark.django_db
    def test_trk_builder_export_reconstructs_valid_tracklet_file(self, tmp_media_root):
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
