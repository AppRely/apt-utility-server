import threading

from django.db import connections
from django.test import TransactionTestCase

from src.video.models import FrameObject
from src.video.services.link_object_service import LinkObjectService
from src.video.tests.factories import (
    FrameObjectFactory,
    ObjectTrackFactory,
    ProjectFactory,
    create_project_frames,
)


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

        assert len(results) >= 1
        for err in errors:
            assert "deadlock" not in str(err).lower()
        assert FrameObject.objects.filter(frame__project_id=project, object_id=1, is_active=True).count() >= 4
