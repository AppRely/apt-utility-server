import pytest

from src.video.models import ObjectLinkingSuggestion
from src.video.services.object_linking_suggestion_service import ObjectLinkingService
from src.video.services.trajectory_clip_suggestion_service import TrajectoryClipSuggestionService
from src.video.services.trajectory_matching_service import (
    CoordinateCentroid,
    MatchingContext,
    PredictedDistanceMetric,
    TrajectoryMatchingService,
    TrajectorySampleRepository,
)
from src.video.tests.factories import (
    FrameObjectFactory,
    ObjectTrackFactory,
    ProjectFactory,
    VideoFrameFactory,
    create_project_frames,
)


class _FakeClipRepository:
    def __init__(self, samples, fps=30.0):
        self._samples = samples
        self._fps = fps

    def project_fps(self, project_id):
        return self._fps

    def fetch(self, *, project_id, object_id, start_frame, end_frame):
        return self._samples


class _FakeMatchingRepository:
    def source_samples(self, *, project_id, object_id, break_start, break_end):
        before = [(0, (0.0, 0.0)), (1, (5.0, 0.0)), (2, (10.0, 0.0))]
        after = [(5, (25.0, 0.0)), (6, (30.0, 0.0))]
        return before, after

    def candidates(self, *, project_id, source_object_id, target_frame, end_frame):
        return {
            2: [(3, (15.0, 0.0)), (4, (20.0, 0.0))],
            3: [(3, (500.0, 500.0)), (4, (520.0, 520.0))],
        }


class TestSuggestionAndMatchingServices:
    def test_clip_and_matching_services_with_injected_repositories(self):
        samples = [(i, [[float(i), 0.0]]) for i in range(10)]
        samples[6] = (6, [[100.0, 0.0]])
        clip_service = TrajectoryClipSuggestionService(repository=_FakeClipRepository(samples))
        clip_result = clip_service.suggest(project_id=1, object_id=1, start_frame=0, end_frame=9, limit=3)
        assert len(clip_result["suggestions"]) >= 1
        assert clip_result["suggestions"][0]["peak_frame"] == 6

        match_service = TrajectoryMatchingService(repository=_FakeMatchingRepository())
        match_result = match_service.suggest(project_id=1, object_id=1, break_start=3, break_end=4, limit=5)
        assert match_result["suggestions"][0]["object_id"] == 2

    @pytest.mark.django_db
    def test_coordinate_centroid_and_matching_repository(self):
        assert CoordinateCentroid.extract([0, 0, 10, 20]) == (5.0, 10.0)
        assert CoordinateCentroid.extract([[0, 0], [10, 20]]) == (5.0, 10.0)
        assert CoordinateCentroid.extract([]) is None

        project = ProjectFactory()
        frames = [VideoFrameFactory(project_id=project, frame_no=i) for i in range(6)]
        ObjectTrackFactory(project_id=project, object_id=1, start_frame=0, end_frame=5)
        ObjectTrackFactory(project_id=project, object_id=2, start_frame=3, end_frame=5)
        FrameObjectFactory(frame=frames[0], object_id=1, coordinates=[[0.0, 0.0]])
        FrameObjectFactory(frame=frames[1], object_id=1, coordinates=[[10.0, 0.0]])
        FrameObjectFactory(frame=frames[5], object_id=1, coordinates=[[50.0, 0.0]])
        FrameObjectFactory(frame=frames[3], object_id=2, coordinates=[[30.0, 0.0]])
        FrameObjectFactory(frame=frames[4], object_id=2, coordinates=[[40.0, 0.0]])

        before, after = TrajectorySampleRepository.source_samples(
            project_id=project.project_id,
            object_id=1,
            break_start=2,
            break_end=2,
        )
        assert before == [(0, (0.0, 0.0)), (1, (10.0, 0.0))]
        assert after == [(5, (50.0, 0.0))]

        cands = TrajectorySampleRepository.candidates(
            project_id=project.project_id,
            source_object_id=1,
            target_frame=3,
            end_frame=5,
        )
        assert 2 in cands
        assert cands[2][0] == (3, (30.0, 0.0))

        metric = PredictedDistanceMetric()
        assert metric.score(MatchingContext([], [], [], target_frame=3)) == 0.0
        score = metric.score(
            MatchingContext(
                source_before=before,
                source_after=after,
                candidate=cands[2],
                target_frame=3,
            )
        )
        assert score == pytest.approx(1.0)

    @pytest.mark.django_db(transaction=True)
    def test_object_linking_service_generate_creates_suggestions(self):
        p = ProjectFactory()
        f = create_project_frames(p, 8)
        ObjectTrackFactory(project_id=p, object_id=1, start_frame=0, end_frame=2)
        ObjectTrackFactory(project_id=p, object_id=2, start_frame=4, end_frame=6)
        for i in [0, 1, 2]:
            FrameObjectFactory(frame=f[i], object_id=1, coordinates=[[10.0 * i, 10.0]])
        for i in [4, 5, 6]:
            FrameObjectFactory(frame=f[i], object_id=2, coordinates=[[10.0 * i, 10.0]])

        ObjectLinkingService.generate(project_id=p.project_id)
        assert ObjectLinkingSuggestion.objects.filter(project=p).exists()
