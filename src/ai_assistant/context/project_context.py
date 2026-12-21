from dataclasses import dataclass

from rest_framework.exceptions import NotFound, ValidationError

from src.video.models import FrameObject, Project


@dataclass(frozen=True)
class ProjectContext:
    project: Project
    object_id: int | None = None


def validate_project_context(project_id, object_id=None):
    if project_id is None:
        raise ValidationError({"project_id": "project_id is required."})
    try:
        project = Project.objects.get(project_id=project_id)
    except (Project.DoesNotExist, ValueError, TypeError) as error:
        raise NotFound("Project was not found.") from error

    if object_id is not None:
        exists = FrameObject.objects.filter(
            frame__project_id_id=project.project_id,
            object_id=object_id,
        ).exists()
        if not exists:
            raise NotFound("Object was not found in the requested project.")

    return ProjectContext(project=project, object_id=object_id)
