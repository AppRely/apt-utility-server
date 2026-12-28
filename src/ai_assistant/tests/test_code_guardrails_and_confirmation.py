import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase, override_settings

from src.ai_assistant.agents.code_agent import CodeAgent, classify_code_task
from src.ai_assistant.agents.router import RequestRouter
from src.ai_assistant.claude.client import ClaudeClient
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
                    "target": "MAX_FILE_CHARS = 12_000",
                    "replacement": "MAX_FILE_CHARS = 24_000",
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
                        "target": "<button>Link</button>",
                        "replacement": "<button>Link Objects</button>",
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
                        "target": "const label = 'Link';",
                        "replacement": "const label = 'Merge';",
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

    def test_propose_file_update_rejects_full_file_content(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            target = root / "src" / "components" / "Sidebar.tsx"
            target.parent.mkdir(parents=True)
            target.write_text("const a = 1;\n", encoding="utf-8")

            with override_settings(AI_FRONTEND_PATH=root), self.assertRaises(CodeToolValidationError):
                execute_code_tool(
                    "propose_file_update",
                    {
                        "project": "frontend",
                        "relative_path": "src/components/Sidebar.tsx",
                        "content": "const a = 2;\n",
                        "summary": "Full content should fail",
                    },
                )

    def test_modify_phase_keeps_read_tools_available(self):
        modify_tools = {t["name"] for t in CodeAgent._tools_for_phase(10, 10, 10, task_type="MODIFY")}
        create_tools = {t["name"] for t in CodeAgent._tools_for_phase(10, 10, 10, task_type="CREATE")}
        self.assertIn("read_file", modify_tools)
        self.assertIn("read_file_range", modify_tools)
        self.assertIn("search_content", modify_tools)
        self.assertIn("propose_file_update", modify_tools)
        self.assertNotIn("read_file", create_tools)

    def test_delete_button_edit_in_existing_file_is_not_blocked_as_file_delete(self):
        client = MagicMock()
        client.send_message.return_value = SimpleNamespace(
            content=[SimpleNamespace(type="text", text="Proposed update.")],
            stop_reason="end_turn",
        )
        agent = CodeAgent(claude_client=client)
        result = agent.respond("Change the Delete button color in Sidebar.tsx to yellow")
        client.send_message.assert_called_once()
        self.assertEqual(result["text"], "Proposed update.")

    def test_search_content_supports_single_file_for_large_files(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            target = root / "src" / "components" / "Sidebar.tsx"
            target.parent.mkdir(parents=True)
            lines = [f"const x{i} = {i};" for i in range(500)]
            lines.append("<Button>Delete</Button>")
            target.write_text("\n".join(lines), encoding="utf-8")

            with override_settings(AI_FRONTEND_PATH=root):
                out = execute_code_tool(
                    "search_content",
                    {
                        "project": "frontend",
                        "relative_path": "src/components/Sidebar.tsx",
                        "query": "Delete",
                    },
                )
                self.assertIn("around line 501", out)
                self.assertIn("501: <Button>Delete</Button>", out)

    def test_propose_file_update_allows_large_existing_file_over_60k_chars(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            target = root / "src" / "components" / "Sidebar.tsx"
            target.parent.mkdir(parents=True)
            padding = "x" * 65_000
            target.write_text(f"{padding}\n<Button className='bg-red-500'>Delete</Button>\n", encoding="utf-8")

            with override_settings(AI_FRONTEND_PATH=root):
                staged = execute_code_tool(
                    "propose_file_update",
                    {
                        "project": "frontend",
                        "relative_path": "src/components/Sidebar.tsx",
                        "target": "<Button className='bg-red-500'>Delete</Button>",
                        "replacement": "<Button className='bg-yellow-500'>Delete</Button>",
                        "summary": "Change Delete button to yellow",
                    },
                )
                self.assertTrue(staged["staged"])
                preview = prepare_code_update_preview(
                    project=staged["project"],
                    relative_path=staged["relative_path"],
                    new_content=staged["new_content"],
                    expected_sha256=staged["expected_sha256"],
                    diff_preview=staged["diff_preview"],
                    summary=staged["summary"],
                )
                state = MagicMock()
                state.claim.return_value = {
                    "confirmation_id": "c-60k",
                    "action_kind": "code_update",
                    "payload": preview,
                }
                execution_row = MagicMock(status="PENDING")
                with patch(
                    "src.ai_assistant.write.executor.WriteExecution.objects.get_or_create",
                    return_value=(execution_row, False),
                ):
                    result = execute_confirmed("c-60k", state=state)
                self.assertTrue(result["success"])
                self.assertIn("bg-yellow-500", target.read_text(encoding="utf-8"))

    def test_claude_client_enables_ephemeral_prompt_caching(self):
        sdk = MagicMock()
        sdk.messages.create.return_value = SimpleNamespace(content=[], usage=None)
        client = ClaudeClient(client=sdk, model="claude-sonnet-5-5")

        client.send_message(
            messages=[{"role": "user", "content": "hi"}],
            system_prompt="System rules",
            tools=[{"name": "t1"}, {"name": "t2"}],
        )

        kwargs = sdk.messages.create.call_args.kwargs
        self.assertEqual(
            kwargs["system"],
            [{"type": "text", "text": "System rules", "cache_control": {"type": "ephemeral"}}],
        )
        self.assertNotIn("cache_control", kwargs["tools"][0])
        self.assertEqual(kwargs["tools"][1]["cache_control"], {"type": "ephemeral"})

    @override_settings(AI_ENABLED=True, AI_CODE_AGENT_ENABLED=True)
    def test_router_fast_path_skips_claude_for_explicit_file_edit(self):
        claude = MagicMock()
        code_agent = MagicMock()
        code_agent.safe_respond.return_value = {"agent": "CODE", "text": "Staged diff", "tool_calls": 2}
        router = RequestRouter(claude_client=claude, code_agent=code_agent)

        result = router.route("Change the Delete button color in Sidebar.tsx to yellow")

        claude.send_message.assert_not_called()
        code_agent.safe_respond.assert_called_once()
        self.assertEqual(result["category"], "CODE")

    def test_modify_phase_keeps_full_tool_list_constant_for_cache_stability(self):
        early_tools = [t["name"] for t in CodeAgent._tools_for_phase(0, 0, 0, task_type="MODIFY")]
        late_tools = [t["name"] for t in CodeAgent._tools_for_phase(10, 10, 10, task_type="MODIFY")]
        self.assertEqual(early_tools, late_tools)
