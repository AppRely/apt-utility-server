from unittest.mock import patch

from django.test import SimpleTestCase
from rest_framework.exceptions import NotFound, ValidationError

from src.ai_assistant.context.project_context import validate_project_context


class ProjectContextTests(SimpleTestCase):
    @patch("src.ai_assistant.context.project_context.Project.objects.get")
    def test_existing_project_returns_context(self, get_project):
        project = type("Project", (), {"project_id": 7})()
        get_project.return_value = project

        with patch("src.ai_assistant.context.project_context.FrameObject.objects.filter") as filter_qs:
            filter_qs.return_value.exists.return_value = True
            context = validate_project_context(7, 3)

        self.assertIs(context.project, project)
        self.assertEqual(context.object_id, 3)

    @patch("src.ai_assistant.context.project_context.Project.objects.get")
    def test_missing_project_raises_not_found(self, get_project):
        from src.video.models import Project

        get_project.side_effect = Project.DoesNotExist
        with self.assertRaises(NotFound):
            validate_project_context(999)

    @patch("src.ai_assistant.context.project_context.Project.objects.get")
    def test_missing_object_raises_not_found(self, get_project):
        get_project.return_value = type("Project", (), {"project_id": 7})()
        with patch("src.ai_assistant.context.project_context.FrameObject.objects.filter") as filter_qs:
            filter_qs.return_value.exists.return_value = False
            with self.assertRaises(NotFound):
                validate_project_context(7, 99)

    def test_missing_project_id_is_invalid(self):
        with self.assertRaises(ValidationError):
            validate_project_context(None)
