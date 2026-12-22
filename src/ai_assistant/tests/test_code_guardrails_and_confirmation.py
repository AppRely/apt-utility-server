import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase, override_settings

from src.ai_assistant.agents.code_agent import CodeAgent, classify_code_task
from src.ai_assistant.agents.router import RequestRouter
from src.ai_assistant.tools.code_tools import CodeToolValidationError, execute_code_tool
from src.ai_assistant.write.executor import cancel_confirmed, execute_confirmed
from src.ai_assistant.write.previews import prepare_code_update_preview


class CodeGuardrailsAndConfirmationTests(SimpleTestCase):
    def test_destructive_delete_request_is_blocked_without_calling_claude(self):
        client = MagicMock()
        agent = CodeAgent(claude_client=client)

        result = agent.respond("Delete src/components/dashboard/DynamicVideo.tsx")

        client.send_message.assert_not_called()
        self.assertIn("prohibited", result["text"].lower())

    def test_delete_ui_feature_request_is_not_blocked_as_file_delete(self):
        client = MagicMock()
        client.send_message.return_value = SimpleNamespace(
            content=[SimpleNamespace(type="text", text="Created feature.")],
            stop_reason="end_turn",
        )
        agent = CodeAgent(claude_client=client)

        result = agent.respond("Create a new page to delete trajectories")

        client.send_message.assert_called_once()
        self.assertEqual(result["text"], "Created feature.")

    def test_update_file_rejects_empty_content(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            target = root / "src" / "components" / "ai_generated_demo" / "ai_generated_Demo.tsx"
            target.parent.mkdir(parents=True)
            target.write_text("export default function Demo() { return null; }\n", encoding="utf-8")

            with override_settings(AI_FRONTEND_PATH=root), self.assertRaises(CodeToolValidationError):
                execute_code_tool(
                    "update_file",
                    {
                        "project": "frontend",
                        "relative_path": "src/components/ai_generated_demo/ai_generated_Demo.tsx",
                        "content": "   \n  ",
                    },
                )

    def test_propose_file_update_blocks_protected_backend_paths(self):
        with self.assertRaises(CodeToolValidationError):
            execute_code_tool(
                "propose_file_update",
                {
                    "project": "backend",
                    "relative_path": "src/ai_assistant/tools/code_tools.py",
                    "content": "# modified",
                    "summary": "Modify guardrails",
                },
            )

    def test_propose_file_update_does_not_modify_disk_and_confirms_once(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            target = root / "src" / "components" / "Sidebar.tsx"
            target.parent.mkdir(parents=True)
            original = "export function Sidebar() { return <button>Link</button>; }\n"
            updated = "export function Sidebar() { return <button>Link Objects</button>; }\n"
            target.write_text(original, encoding="utf-8")

            with override_settings(AI_FRONTEND_PATH=root):
                staged = execute_code_tool(
                    "propose_file_update",
                    {
                        "project": "frontend",
                        "relative_path": "src/components/Sidebar.tsx",
                        "content": updated,
                        "summary": "Rename Link button to Link Objects",
                    },
                )
                self.assertEqual(target.read_text(encoding="utf-8"), original)
                self.assertEqual(staged["action_kind"], "code_update")
                self.assertIn("-export function Sidebar()", staged["diff_preview"])

                preview = prepare_code_update_preview(
                    project=staged["project"],
                    relative_path=staged["relative_path"],
                    new_content=staged["new_content"],
                    expected_sha256=staged["expected_sha256"],
                    diff_preview=staged["diff_preview"],
                    summary=staged["summary"],
                )
                state = MagicMock()
                state.claim.side_effect = [
                    {"confirmation_id": "c-1", "action_kind": "code_update", "payload": preview},
                    None,
                ]
                execution_row = MagicMock(status="PENDING")

                with (
                    patch(
                        "src.ai_assistant.write.executor.WriteExecution.objects.get_or_create",
                        return_value=(execution_row, False),
                    ),
                    patch("src.ai_assistant.write.executor.validate_project_context") as validate_ctx,
                ):
                    first = execute_confirmed("c-1", state=state)
                    second = execute_confirmed("c-1", state=state)

                validate_ctx.assert_not_called()
                self.assertTrue(first["success"])
                self.assertEqual(first["status"], "COMPLETED")
                self.assertEqual(target.read_text(encoding="utf-8"), updated)
                self.assertFalse(second["success"])

    def test_confirm_rejects_stale_file_after_concurrent_edit(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            target = root / "src" / "components" / "Sidebar.tsx"
            target.parent.mkdir(parents=True)
            target.write_text("const label = 'Link';\n", encoding="utf-8")

            with override_settings(AI_FRONTEND_PATH=root):
                staged = execute_code_tool(
                    "propose_file_update",
                    {
                        "project": "frontend",
                        "relative_path": "src/components/Sidebar.tsx",
                        "content": "const label = 'Merge';\n",
                        "summary": "Update label",
                    },
                )
                target.write_text("const label = 'Edited Manually';\n", encoding="utf-8")
                preview = prepare_code_update_preview(
                    project=staged["project"],
                    relative_path=staged["relative_path"],
                    new_content=staged["new_content"],
                    expected_sha256=staged["expected_sha256"],
                    diff_preview=staged["diff_preview"],
                    summary=staged["summary"],
                )
                state = MagicMock()
                state.claim.return_value = {"confirmation_id": "c-2", "action_kind": "code_update", "payload": preview}
                execution_row = MagicMock(status="PENDING")

                with patch(
                    "src.ai_assistant.write.executor.WriteExecution.objects.get_or_create",
                    return_value=(execution_row, False),
                ):
                    result = execute_confirmed("c-2", state=state)

                self.assertFalse(result["success"])
                self.assertEqual(target.read_text(encoding="utf-8"), "const label = 'Edited Manually';\n")

    def test_cancel_leaves_file_untouched(self):
        state = MagicMock()
        state.cancel.return_value = {"action_kind": "code_update"}
        result = cancel_confirmed("c-3", state=state)
        self.assertTrue(result["success"])
        self.assertEqual(result["status"], "CANCELLED")

    @override_settings(AI_ENABLED=True, AI_CODE_AGENT_ENABLED=True)
    def test_router_forwards_code_action_to_caller(self):
        claude = MagicMock()
        claude.send_message.return_value = SimpleNamespace(
            content=[SimpleNamespace(type="text", text="CODE")],
            stop_reason="end_turn",
        )
        code_agent = MagicMock()
        code_agent.safe_respond.return_value = {
            "agent": "CODE",
            "text": "Proposed update",
            "tool_calls": 2,
            "action": {"confirmation_id": "c-9", "action_kind": "code_update", "payload": {}},
        }
        router = RequestRouter(claude_client=claude, code_agent=code_agent)
        result = router.route("Update button in Sidebar.tsx")
        self.assertEqual(result["category"], "CODE")
        self.assertEqual(result["action"]["confirmation_id"], "c-9")

    def test_propose_file_update_supports_targeted_snippet_replacement(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            target = root / "src" / "components" / "AIAssistant.tsx"
            target.parent.mkdir(parents=True)
            padding = "\n".join(f"const line{i} = {i};" for i in range(400))
            original = f"{padding}\nconst welcomeMessage = 'Hi';\nconst footer = 'End';\n"
            target.write_text(original, encoding="utf-8")

            with override_settings(AI_FRONTEND_PATH=root):
                staged = execute_code_tool(
                    "propose_file_update",
                    {
                        "project": "frontend",
                        "relative_path": "src/components/AIAssistant.tsx",
                        "target": "const welcomeMessage = 'Hi';",
                        "replacement": "// Greeting\nconst welcomeMessage = 'Hi';",
                        "summary": "Add comment above welcomeMessage",
                    },
                )
                self.assertTrue(staged["staged"])
                self.assertIn("// Greeting\nconst welcomeMessage = 'Hi';", staged["new_content"])
                self.assertIn("const line399 = 399;", staged["new_content"])

                with self.assertRaises(CodeToolValidationError):
                    execute_code_tool(
                        "propose_file_update",
                        {
                            "project": "frontend",
                            "relative_path": "src/components/AIAssistant.tsx",
                            "target": "nonexistent snippet",
                            "replacement": "other",
                            "summary": "Missing target",
                        },
                    )

    def test_classify_code_task_detects_add_in_existing_file_as_modify(self):
        self.assertEqual(
            classify_code_task("Add a brief JSDoc comment above welcomeMessage in src/components/AIAssistant.tsx"),
            "MODIFY",
        )
        self.assertEqual(classify_code_task("Create a new page to list missing frames"), "CREATE")
