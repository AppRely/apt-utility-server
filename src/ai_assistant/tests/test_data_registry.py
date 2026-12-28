from unittest.mock import patch

from django.test import SimpleTestCase

from src.ai_assistant.tools.data_registry import (
    DATA_TOOLS,
    MAX_DATA_TOOL_CALLS,
    execute_data_tool,
)


class DataRegistryTests(SimpleTestCase):
    def test_all_ten_tools_have_schemas_and_functions(self):
        self.assertEqual(len(DATA_TOOLS), 10)
        for tool in DATA_TOOLS:
            self.assertIn("name", tool)
            self.assertIn("input_schema", tool)
            self.assertEqual(tool["input_schema"]["type"], "object")

    @patch("src.ai_assistant.tools.data_registry.TOOL_FUNCTIONS")
    def test_registered_tool_is_executed(self, functions):
        functions.__contains__.return_value = True
        functions.get.return_value = lambda **kwargs: {"project_id": kwargs["project_id"]}

        result = execute_data_tool("get_project_object_count", {"project_id": 7})

        self.assertEqual(result, {"success": True, "data": {"project_id": 7}})

    def test_unknown_tool_is_rejected(self):
        result = execute_data_tool("write_objects", {})
        self.assertFalse(result["success"])

    def test_tool_limit_is_enforced(self):
        result = execute_data_tool("get_project_object_count", {"project_id": 7}, call_count=MAX_DATA_TOOL_CALLS)
        self.assertFalse(result["success"])
        self.assertIn("limit", result["error"])

    @patch("src.ai_assistant.tools.data_registry.TOOL_FUNCTIONS")
    def test_unexpected_adapter_error_is_safe(self, functions):
        functions.get.return_value = lambda **kwargs: (_ for _ in ()).throw(RuntimeError("secret details"))

        result = execute_data_tool("get_project_object_count", {"project_id": 7})

        self.assertEqual(result, {"success": False, "error": "DATA tool execution failed."})
