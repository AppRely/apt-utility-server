import pytest

from src.video.models import FrameConfusion
from src.video.services.confusion_service import ConfusionTableService
from src.video.services.confusion_store_service import ConfusionStoreService
from src.video.tests.factories import (
    FrameConfusionFactory,
    FrameObjectFactory,
    ProjectFactory,
    VideoFrameFactory,
)


@pytest.mark.django_db
class TestConfusionServices:
    def test_confusion_store_generate_and_fetch_frame_objects(self):
        project = ProjectFactory()
        frame0 = VideoFrameFactory(project_id=project, frame_no=0)
        FrameObjectFactory(frame=frame0, object_id=1, coordinates={"x": 100.0, "y": 100.0})
        FrameObjectFactory(frame=frame0, object_id=2, coordinates=[[110.0, 105.0], [112.0, 107.0]])
        FrameObjectFactory(frame=frame0, object_id=3, coordinates=[120.0, 110.0])
        FrameObjectFactory(frame=frame0, object_id=4, coordinates=[])

        objs = ConfusionStoreService._fetch_frame_objects(project_id=project.project_id, frame_no=0)
        assert {o["object_id"] for o in objs} == {1, 2, 3}

        result = ConfusionStoreService.generate(project_id=project.project_id)
        project.refresh_from_db()
        assert result["status"] == "success"
        assert result["crowd_events_stored"] == 1
        assert project.confusion_status == "COMPLETED"
        event = FrameConfusion.objects.get(project=project)
        assert event.event_type == "CROWD"
        assert event.nearby_object_count == 2

    def test_confusion_store_generate_below_threshold_stores_zero_events(self):
        project = ProjectFactory()
        frame0 = VideoFrameFactory(project_id=project, frame_no=0)
        FrameObjectFactory(frame=frame0, object_id=1, coordinates=[[10.0, 10.0]])
        result = ConfusionStoreService.generate(project_id=project.project_id)
        project.refresh_from_db()
        assert result["crowd_events_stored"] == 0
        assert project.confusion_status == "COMPLETED"

    def test_confusion_table_service_filters_and_orders(self):
        project = ProjectFactory()
        e1 = FrameConfusionFactory(
            project=project,
            frame_no=5,
            current_object_id=1,
            confusion_score=0.4,
            is_crowded=False,
            event_type="AMBIGUITY",
        )
        e2 = FrameConfusionFactory(
            project=project,
            frame_no=15,
            current_object_id=2,
            confusion_score=0.9,
            is_crowded=True,
            event_type="CROWD",
        )

        rows = list(
            ConfusionTableService.fetch(
                project_id=project.project_id,
                start_frame=10,
                end_frame=20,
                query_params={
                    "is_crowded": "true",
                    "event_type": "CROWD",
                    "min_score": 0.5,
                    "ordering": "invalid_column",
                },
            )
        )
        assert [r.id for r in rows] == [e2.id]
        assert e1.id not in [r.id for r in rows]
