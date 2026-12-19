from types import SimpleNamespace
from unittest.mock import Mock

from django.test import SimpleTestCase, override_settings

from src.ai_assistant.agents.data_agent import DataAgent
from src.ai_assistant.claude.token_tracking import reset_usage, start_usage_tracking


def text_response(text):
    return SimpleNamespace(content=[SimpleNamespace(type="text", text=text)])


def tool_response(name, tool_id="tool-1", arguments=None):
    return SimpleNamespace(content=[SimpleNamespace(type="tool_use", name=name, id=tool_id, input=arguments or {})])


class DataAgentTests(SimpleTestCase):
    def tearDown(self):
        reset_usage()

    @override_settings(AI_MAX_TOKENS=2048)
    def test_final_text_without_tools(self):
        client = Mock()
        client.send_message.return_value = text_response("There are no gaps.")
        start_usage_tracking()

        result = DataAgent(client).respond("Find gaps", project_id=7)

        self.assertEqual(result["agent"], "DATA")
        self.assertEqual(result["text"], "There are no gaps.")
        self.assertEqual(result["tool_calls"], [])
        client.send_message.assert_called_once()

    def test_one_tool_call_uses_anthropic_tool_result_format(self):
        client = Mock()
        client.send_message.side_effect = [
            tool_response("get_project_object_count", arguments={"project_id": 7}),
            text_response("Project 7 has two objects."),
        ]
        executor = Mock(return_value={"success": True, "data": {"object_count": 2}})

        result = DataAgent(client, executor).respond("How many objects?", project_id=7)

        self.assertEqual(result["text"], "Project 7 has two objects.")
        executor.assert_called_once_with("get_project_object_count", {"project_id": 7}, call_count=0)
        second_call = client.send_message.call_args_list[1].kwargs
        tool_results = second_call["messages"][-1]["content"]
        self.assertEqual(tool_results[0]["type"], "tool_result")
        self.assertEqual(tool_results[0]["tool_use_id"], "tool-1")

    def test_multiple_tools_are_executed_and_returned(self):
        client = Mock()
        client.send_message.side_effect = [
            SimpleNamespace(
                content=[
                    SimpleNamespace(type="tool_use", name="get_project_object_count", id="a", input={"project_id": 7}),
                    SimpleNamespace(type="tool_use", name="get_trajectory_lengths", id="b", input={"project_id": 7}),
                ]
            ),
            text_response("Project data retrieved."),
        ]
        executor = Mock(side_effect=[{"success": True, "data": {}}, {"success": True, "data": {}}])

        result = DataAgent(client, executor).respond("Summarize project 7")

        self.assertEqual(executor.call_count, 2)
        self.assertEqual(len(result["tool_calls"]), 2)

    def test_unknown_tool_result_is_forwarded_as_error(self):
        client = Mock()
        client.send_message.side_effect = [tool_response("unknown"), text_response("The tool was unavailable.")]
        executor = Mock(return_value={"success": False, "error": "Unknown DATA tool."})

        result = DataAgent(client, executor).respond("Get data")

        self.assertEqual(result["text"], "The tool was unavailable.")
        self.assertFalse(result["tool_calls"][0]["success"])

    def test_tool_calls_are_bounded(self):
        client = Mock()
        client.send_message.return_value = tool_response("get_project_object_count")
        executor = Mock(return_value={"success": False, "error": "limit"})

        with self.assertRaisesRegex(RuntimeError, "limit"):
            DataAgent(client, executor).respond("Repeat")

    def test_missing_project_context_is_sent_without_inventing_one(self):
        client = Mock()
        client.send_message.return_value = text_response("Please provide a project ID.")

        result = DataAgent(client).respond("Find gaps")

        self.assertEqual(result["text"], "Please provide a project ID.")
        request = client.send_message.call_args.kwargs["messages"][0]["content"]
        self.assertNotIn("project_id=", request)

    @override_settings(AI_MAX_TOKENS=2048)
    def test_empty_response_is_rejected(self):
        client = Mock()
        client.send_message.return_value = SimpleNamespace(content=[])

        with self.assertRaisesRegex(RuntimeError, "empty DATA response"):
            DataAgent(client).respond("Get data")

    def test_safe_response_hides_provider_and_internal_errors(self):
        client = Mock()
        client.send_message.side_effect = RuntimeError("secret backend details")

        result = DataAgent(client).safe_respond("Get data")

        self.assertEqual(result["text"], "The DATA request could not be completed safely.")
        self.assertNotIn("secret", result["text"])
