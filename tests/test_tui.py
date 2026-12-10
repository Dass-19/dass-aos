"""Tests for the interactive Textual TUI (`aos tui`) using Textual Pilot."""
from __future__ import annotations

import asyncio
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from dass_aos.bootstrap import init_project

try:
    import textual  # noqa: F401
    TEXTUAL_AVAILABLE = True
except ImportError:
    TEXTUAL_AVAILABLE = False


@unittest.skipUnless(TEXTUAL_AVAILABLE, "optional `[tui]` dependency (textual) not installed")
class TestAosTui(unittest.TestCase):
    def setUp(self):
        self.temp_dir = Path(tempfile.mkdtemp())
        self.project_root = self.temp_dir / "repo"
        self.project_root.mkdir()
        init_project(self.project_root, project_name="tui-demo", tools=["antigravity"])
        for p in (self.project_root / ".aos" / "plans" / "active").glob("*.md"):
            p.unlink()
        (self.project_root / ".aos" / "plans" / "active" / "001-demo.md").write_text(
            "# Plan: Feature — TUI Pilot\n\n"
            "- [x] Fase 1: Discovery\n"
            "- [ ] Fase 2: Implementación\n",
            encoding="utf-8",
        )
        (self.project_root / ".aos" / "knowledge" / "gotchas" / "demo-gotcha.md").write_text(
            "---\ntitle: Demo TUI Gotcha\nseverity: high\nstatus: abierta\n---\n\n# Demo\n",
            encoding="utf-8",
        )

        # Simulate an Antigravity session + background task
        self.claude_home = self.temp_dir / "claude_home"
        self.agy_home = self.temp_dir / "agy_home"
        self.claude_home.mkdir()
        conv_dir = self.agy_home / "brain" / "conv-pilot" / ".system_generated"
        (conv_dir / "logs").mkdir(parents=True)
        (conv_dir / "tasks").mkdir(parents=True)
        seen = self.project_root / ".aos" / "native" / "antigravity-seen.txt"
        seen.parent.mkdir(parents=True, exist_ok=True)
        seen.write_text("conv-pilot\n", encoding="utf-8")
        (conv_dir / "logs" / "transcript.jsonl").write_text(
            json.dumps({
                "step_index": 0,
                "type": "PLANNER_RESPONSE",
                "status": "DONE",
                "created_at": "2026-11-16T10:50:00Z",
                "input_tokens": 1200,
                "cache_read_tokens": 8000,
                "output_tokens": 350,
                "tool_calls": [{"name": "edit_file", "arguments": {"Path": "app.py"}}],
            }) + "\n",
            encoding="utf-8",
        )
        (conv_dir / "tasks" / "task-1.log").write_text("Running checks...\nOK\n", encoding="utf-8")

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_tui_mounts_renders_telemetry_switches_tabs_and_searches_rag(self):
        from textual.widgets import DataTable, TabbedContent

        from dass_aos.tui.app import AosTuiApp

        async def _exercise():
            app = AosTuiApp(
                project_root=self.project_root,
                interval=10.0,
                claude_home=self.claude_home,
                antigravity_home=self.agy_home,
            )
            async with app.run_test(size=(130, 40)) as pilot:
                for _ in range(40):
                    await pilot.pause(0.15)
                    if app.snapshot is not None:
                        break
                self.assertIsNotNone(app.snapshot)
                self.assertEqual(app.snapshot.status_report.state, "Working")

                phases_table = app.query_one("#dash-phases-table", DataTable)
                self.assertEqual(phases_table.row_count, 2)

                tabs = app.query_one("#main-tabs", TabbedContent)
                await pilot.press("2")
                self.assertEqual(tabs.active, "tab-plans")
                plans_table = app.query_one("#plans-table", DataTable)
                if plans_table.row_count >= 2:
                    initial_doc = app._selected_doc_key
                    plans_table.focus()
                    await pilot.press("down")
                    await pilot.pause(0.15)
                    self.assertNotEqual(app._selected_doc_key, initial_doc)
                    # Applying the same snapshot must preserve cursor row & doc selection
                    selected_before = app._selected_doc_key
                    cursor_before = plans_table.cursor_row
                    app._apply_snapshot(app.snapshot)
                    self.assertEqual(app._selected_doc_key, selected_before)
                    self.assertEqual(plans_table.cursor_row, cursor_before)

                await pilot.press("3")
                self.assertEqual(tabs.active, "tab-agents")
                sess_table = app.query_one("#agents-sessions-table", DataTable)
                self.assertEqual(sess_table.row_count, 1)
                tasks_table = app.query_one("#agents-tasks-table", DataTable)
                self.assertEqual(tasks_table.row_count, 1)

                await pilot.press("4")
                self.assertEqual(tabs.active, "tab-git")

                await pilot.press("5")
                self.assertEqual(tabs.active, "tab-console")

                await pilot.press("6")
                self.assertEqual(tabs.active, "tab-tokens")
                # Tab 2 (Docs & Memoria) includes Gotchas & LEDGER alongside Plans/Specs/ADRs
                self.assertTrue(any(k.startswith("gotcha:") for k in app._doc_paths))
                self.assertGreaterEqual(app.query_one("#tokens-cat-table", DataTable).row_count, 1)
                self.assertGreaterEqual(app.query_one("#tokens-tools-table", DataTable).row_count, 1)
                self.assertGreaterEqual(app.query_one("#tokens-sessions-table", DataTable).row_count, 1)
                self.assertGreaterEqual(app.query_one("#tokens-harness-table", DataTable).row_count, 1)
                self.assertTrue(app.query_one("#tokens-cat-table").display)
                self.assertFalse(app.query_one("#tokens-models-table").display)
                await pilot.click("#btn-tok-models")
                await pilot.pause(0.1)
                self.assertTrue(app.query_one("#tokens-models-table").display)
                self.assertFalse(app.query_one("#tokens-cat-table").display)
                await pilot.click("#btn-tok-modules")
                await pilot.pause(0.1)
                self.assertTrue(app.query_one("#tokens-modules-table").display)
                await pilot.click("#btn-tok-cat")
                await pilot.pause(0.1)
                self.assertTrue(app.query_one("#tokens-cat-table").display)
                await pilot.press("z")
                await pilot.pause(0.15)
                self.assertEqual(app.screen.__class__.__name__, "ZoomScreen")
                await pilot.press("escape")
                await pilot.pause(0.15)

                # Gonzo-inspired controls: Space pause, ? help modal, z zoom modal, t theme cycle
                await pilot.press("1")
                await pilot.press("space")
                self.assertTrue(app._paused)
                await pilot.press("space")
                self.assertFalse(app._paused)

                await pilot.press("question_mark")
                await pilot.pause(0.15)
                self.assertEqual(app.screen.__class__.__name__, "HelpScreen")
                # Background snapshot refresh while modal is stacked must not raise NoMatches
                app._apply_snapshot(app.snapshot)
                # Clicking an action in the Controls Menu executes it and dismisses the modal
                await pilot.click("#btn-menu-pause")
                await pilot.pause(0.15)
                self.assertNotEqual(app.screen.__class__.__name__, "HelpScreen")
                self.assertTrue(app._paused)
                await pilot.press("space")
                self.assertFalse(app._paused)

                await pilot.press("z")
                await pilot.pause(0.15)
                self.assertEqual(app.screen.__class__.__name__, "ZoomScreen")
                await pilot.press("escape")
                await pilot.pause(0.15)

                await pilot.press("t")
                self.assertIn("theme-emerald", app.screen.classes)

        asyncio.run(_exercise())

    def test_tui_runner_executes_doctor_command_non_blocking(self):
        from textual.widgets import Static, TabbedContent

        from dass_aos.tui.app import AosTuiApp

        async def _exercise():
            app = AosTuiApp(
                project_root=self.project_root,
                interval=10.0,
                claude_home=self.claude_home,
                antigravity_home=self.agy_home,
            )
            async with app.run_test(size=(130, 40)) as pilot:
                await pilot.pause(0.3)
                await pilot.press("5")
                await pilot.click("#btn-doctor")
                # Wait for subprocess worker to complete
                for _ in range(30):
                    await pilot.pause(0.2)
                    if not app._runner_busy and app._runner_jobs:
                        break
                tabs = app.query_one("#main-tabs", TabbedContent)
                self.assertEqual(tabs.active, "tab-console")
                self.assertTrue(app._runner_jobs)
                self.assertEqual(app._runner_jobs[0].status, "finished")
                status_text = str(app.query_one("#runner-status-bar", Static).render())
                self.assertIn("PASSED", status_text)

        asyncio.run(_exercise())

    def test_tui_lazy_tabs_herdr_session_controls_mute_and_voice(self):
        from textual.widgets import DataTable, Input, TabbedContent

        from dass_aos.tui.app import AosTuiApp

        async def _exercise():
            app = AosTuiApp(
                project_root=self.project_root,
                interval=10.0,
                claude_home=self.claude_home,
                antigravity_home=self.agy_home,
            )
            async with app.run_test(size=(130, 42)) as pilot:
                for _ in range(40):
                    await pilot.pause(0.15)
                    if app.snapshot is not None:
                        break
                self.assertIsNotNone(app.snapshot)

                # CA-1: While on tab-overview, inactive tabs are marked dirty until visited
                self.assertIn("tab-tokens", app._dirty_tabs)
                await pilot.press("3")
                tabs = app.query_one("#main-tabs", TabbedContent)
                self.assertEqual(tabs.active, "tab-agents")
                self.assertNotIn("tab-agents", app._dirty_tabs)

                # CA-4: Toggle mute with `m`
                self.assertFalse(app.alerts.muted)
                await pilot.press("m")
                self.assertTrue(app.alerts.muted)

                # CA-5: Create a new named Herdr-style session via `#btn-agent-new` / action
                sess_table = app.query_one("#agents-sessions-table", DataTable)
                before_rows = sess_table.row_count
                app.action_new_agent_session()
                await pilot.pause(0.15)
                self.assertEqual(sess_table.row_count, before_rows + 1)

                # CA-6: Toggle voice mode on selected session
                selected_key = app._selected_session_key
                self.assertIsNotNone(selected_key)
                app.action_toggle_voice_mode()
                self.assertTrue(app.controller.is_voice_enabled(selected_key))

                # CA-5: Prompt input exists in Tab 3
                prompt_input = app.query_one("#agent-prompt-input", Input)
                self.assertIsNotNone(prompt_input)

                # CA-7: Live embedded PTY terminal widget exists in Tab 3 and supports Terminal Mode + View toggle
                from dass_aos.tui.pty_terminal import AgentTerminalWidget

                # Enrich selected session with multi-line metadata to verify terminal viewport does not collapse (H1)
                sel_sess = app._sessions_by_key[app._selected_session_key]
                sel_sess.workflows = ["Workflow: coordinar.js", "Skill: phased-delivery", "Skill: adversarial-review"]
                sel_sess.subagents = ["R1 Risk", "R2 Resilience", "R3 UX", "R4 Reliability"]
                sel_sess.touched_files = ["dass_aos/telemetry.py", "dass_aos/tui/app.py", "dass_aos/tui/pty_terminal.py"]
                sel_sess.recent_tools = ["read_file", "edit_file", "run_command", "invoke_subagent"]
                app._last_session_sig = None
                app._render_selected_session()
                await pilot.pause(0.15)

                term_widget = app.query_one("#agent-terminal-pane", AgentTerminalWidget)
                self.assertIsNotNone(term_widget)
                self.assertGreaterEqual(term_widget.size.height, 12)

                # Focusing terminal widget must capture keys (v, q, 1, space) without leaking to App.BINDINGS (H3)
                term_widget.focus()
                await pilot.pause(0.05)
                await pilot.press("v", "1", "space")
                await pilot.pause(0.05)
                self.assertEqual(tabs.active, "tab-agents")
                self.assertFalse(app._paused)
                await pilot.press("ctrl+g")
                await pilot.pause(0.05)

                # Toggle between Terminal PTY view, Subagent Graph view (`g`), and Inspector view
                await pilot.press("g")
                await pilot.pause(0.1)
                self.assertEqual(app._agent_right_mode, "graph")
                self.assertIn("Grafo de Subagentes", str(app.query_one("#agents-activity-box").border_title))
                app.action_toggle_agent_view()
                await pilot.pause(0.1)
                self.assertEqual(app._agent_right_mode, "inspector")
                app.action_toggle_agent_view()
                await pilot.pause(0.1)
                self.assertEqual(app._agent_right_mode, "terminal")

        asyncio.run(_exercise())

    def test_zoom_screen_does_not_ping_pong_pty_resize_on_tick(self):
        from unittest import mock

        from dass_aos.tui.app import AosTuiApp, ZoomScreen
        from dass_aos.tui.pty_terminal import AgentTerminalWidget, PtySession

        async def _exercise():
            app = AosTuiApp(
                project_root=self.project_root,
                interval=10.0,
                claude_home=self.claude_home,
                antigravity_home=self.agy_home,
            )
            async with app.run_test(size=(130, 36)) as pilot:
                for _ in range(40):
                    await pilot.pause(0.1)
                    if app.snapshot is not None:
                        break
                await pilot.press("3")
                await pilot.pause(0.15)
                skey = app._selected_session_key
                fake_pty = PtySession(skey, ["cmd"], self.project_root, cols=66, rows=12)
                fake_pty.alive = True
                app.controller.pty_sessions[skey] = fake_pty
                term = app.query_one("#agent-terminal-pane", AgentTerminalWidget)
                term.attach_pty(fake_pty)
                await pilot.pause(0.1)

                sizes_seen = []
                orig_resize = fake_pty.resize

                def _spy_resize(cols: int, rows: int) -> None:
                    sizes_seen.append((cols, rows))
                    orig_resize(cols, rows)

                with mock.patch.object(fake_pty, "resize", side_effect=_spy_resize):
                    await pilot.press("z")
                    await pilot.pause(0.35)
                    self.assertIsInstance(app.screen, ZoomScreen)
                    sizes_seen.clear()
                    # Simulate _tick_pty firing while output arrives in ZoomScreen
                    fake_pty.screen.feed("nueva salida\r\n")
                    with mock.patch.object(app.controller, "poll_all_ptys", return_value=True):
                        app._tick_pty()
                        await pilot.pause(0.1)
                    # Hidden #agent-terminal-pane must NOT shrink PTY below Zoom width while zoomed
                    for c, _r in sizes_seen:
                        self.assertGreaterEqual(c, 95)

        asyncio.run(_exercise())

    def test_clean_pty_exit_closes_terminal_and_returns_focus(self):
        import sys

        from dass_aos.tui.app import AosTuiApp, ZoomScreen
        from dass_aos.tui.pty_terminal import AgentTerminalWidget

        async def _exercise():
            app = AosTuiApp(
                project_root=self.project_root,
                interval=10.0,
                claude_home=self.claude_home,
                antigravity_home=self.agy_home,
            )
            async with app.run_test(size=(130, 36)) as pilot:
                for _ in range(40):
                    await pilot.pause(0.1)
                    if app.snapshot is not None:
                        break
                await pilot.press("3")
                await pilot.pause(0.15)
                skey = app._selected_session_key
                sess = app._sessions_by_key[skey]
                term = app.query_one("#agent-terminal-pane", AgentTerminalWidget)

                # Launch a real short interactive process that exits with code 0 on `/exit`
                pty_s = app.controller.open_or_attach_pty(
                    sess,
                    cols=70,
                    rows=18,
                    command_override=[
                        sys.executable,
                        "-u",
                        "-c",
                        "import sys; print('READY', flush=True); line = sys.stdin.readline().strip(); print('BYE:' + line, flush=True)",
                    ],
                )
                term.attach_pty(pty_s)
                term.focus()
                await pilot.press("ctrl+g")
                await pilot.pause(0.05)
                await pilot.press("z")
                await pilot.pause(0.2)
                self.assertIsInstance(app.screen, ZoomScreen)

                # Simulate user typing `/exit` + Enter inside Zoom terminal -> process exits with code 0
                pty_s.write("/exit\r\n")
                for _ in range(30):
                    await pilot.pause(0.1)
                    if skey not in app.controller.pty_sessions and not isinstance(app.screen, ZoomScreen):
                        break

                self.assertNotIn(skey, app.controller.pty_sessions)
                self.assertIsNone(term.pty_session)
                self.assertNotIsInstance(app.screen, ZoomScreen)
                self.assertNotIsInstance(app.focused, AgentTerminalWidget)

        asyncio.run(_exercise())

    def test_terminal_zoom_works_directly_from_pty_focus_without_ctrl_g(self):
        from unittest import mock
        from dass_aos.tui.app import AosTuiApp, ZoomScreen
        from dass_aos.tui.pty_terminal import AgentTerminalWidget, PtySession

        async def _run():
            app = AosTuiApp(
                self.project_root,
                interval=60.0,
                claude_home=self.claude_home,
                antigravity_home=self.agy_home,
            )
            async with app.run_test(size=(140, 40)) as pilot:
                await pilot.pause(0.5)
                for _ in range(30):
                    if app.snapshot is not None and not app._refreshing:
                        break
                    await pilot.pause(0.1)
                app._paused = True
                await pilot.press("3")
                await pilot.pause(0.3)

                term = app.query_one("#agent-terminal-pane", AgentTerminalWidget)
                skey = app._selected_session_key
                self.assertIsNotNone(skey)
                fake_pty = PtySession(skey, ["cmd"], self.project_root, cols=80, rows=20)
                fake_pty.alive = True
                fake_pty.screen.feed("\x1b[2J\x1b[H> ready")

                # 1) No live PTY attached: focusing terminal pane must NOT swallow `z`
                term.focus()
                await pilot.pause(0.1)
                with mock.patch.object(app.controller, "check_cli_availability", return_value={"installed": True}), \
                     mock.patch.object(app.controller, "open_or_attach_pty", return_value=fake_pty):
                    await pilot.press("z")
                    await pilot.pause(0.2)
                    self.assertIsInstance(app.screen, ZoomScreen)
                    # Exit fullscreen directly with Alt+Z (no Ctrl+G needed)
                    await pilot.press("alt+z")
                    await pilot.pause(0.2)
                    self.assertNotIsInstance(app.screen, ZoomScreen)

                # 2) Live PTY attached & focused (Modo Terminal): Alt+Z zooms directly without Ctrl+G
                app.controller.pty_sessions[skey] = fake_pty
                term.attach_pty(fake_pty)
                term.focus()
                await pilot.pause(0.1)
                self.assertIs(app.focused, term)
                await pilot.press("alt+z")
                await pilot.pause(0.2)
                self.assertIsInstance(app.screen, ZoomScreen)
                # Exit fullscreen with F10 directly from ZoomScreen PTY
                await pilot.press("f10")
                await pilot.pause(0.2)
                self.assertNotIsInstance(app.screen, ZoomScreen)

                # 3) Ctrl+Z toggles fullscreen without typing into the CLI
                with mock.patch.object(fake_pty, "write", return_value=True) as m_write:
                    term.focus()
                    await pilot.pause(0.1)
                    await pilot.press("ctrl+z")
                    await pilot.pause(0.2)
                    self.assertIsInstance(app.screen, ZoomScreen)
                    await pilot.press("ctrl+z")
                    await pilot.pause(0.2)
                    self.assertNotIsInstance(app.screen, ZoomScreen)
                    self.assertIs(app.focused, term)  # back in Modo Terminal
                    # 4) Ctrl+G inside fullscreen exits to Modo Navegación, so `z` zooms instead of typing
                    await pilot.press("ctrl+z")
                    await pilot.pause(0.2)
                    await pilot.press("ctrl+g")
                    await pilot.pause(0.3)
                    self.assertNotIsInstance(app.screen, ZoomScreen)
                    self.assertIsNot(app.focused, term)
                    m_write.assert_not_called()

                # Clean up fake session so unmount doesn't touch OS handles
                fake_pty.alive = False
                app.controller.pty_sessions.pop(skey, None)

        asyncio.run(_run())

    def test_voice_button_works_for_cc_and_agy_and_updates_speaking_state_cleanly(self):
        from unittest import mock
        from textual.widgets import Button
        from dass_aos.telemetry import AgentSessionInfo
        from dass_aos.tui.app import AosTuiApp
        from dass_aos.tui.pty_terminal import PtySession

        async def _run():
            app = AosTuiApp(
                self.project_root,
                interval=60.0,
                claude_home=self.claude_home,
                antigravity_home=self.agy_home,
            )
            async with app.run_test(size=(140, 40)) as pilot:
                await pilot.pause(0.5)
                for _ in range(30):
                    if app.snapshot is not None and not app._refreshing:
                        break
                    await pilot.pause(0.1)
                app._paused = True
                await pilot.press("3")
                await pilot.pause(0.3)

                btn_voice = app.query_one("#btn-agent-voice", Button)

                # 1) Active Claude Code (cc) session with live PTY
                cc_sess = AgentSessionInfo(tool="claude-code", session_id="cc-live", title="CC Live", status="active")
                cc_key = "claude-code:cc-live"
                app._sessions_by_key[cc_key] = cc_sess
                app._selected_session_key = cc_key
                cc_pty = PtySession(cc_key, ["claude"], self.project_root, cols=80, rows=20)
                cc_pty.alive = True
                app.controller.pty_sessions[cc_key] = cc_pty
                cc_writes: list[str] = []
                with mock.patch.object(cc_pty, "write", side_effect=lambda d, **kw: (cc_writes.append(d), True)[1]):
                    app.action_toggle_voice_mode()
                    for _ in range(30):  # CR goes out on a 0.15s timer; poll instead of a fixed pause
                        if len(cc_writes) >= 2:
                            break
                        await pilot.pause(0.1)
                    self.assertEqual(cc_writes, ["/voice", "\r"])
                    self.assertEqual(str(btn_voice.label), "Voz ON")
                    cc_writes.clear()
                    app.action_toggle_voice_mode()
                    for _ in range(30):  # CR goes out on a 0.15s timer; poll instead of a fixed pause
                        if len(cc_writes) >= 2:
                            break
                        await pilot.pause(0.1)
                    self.assertEqual(cc_writes, ["/voice", "\r"])
                    self.assertEqual(str(btn_voice.label), "Voz")
                cc_pty.alive = False
                app.controller.pty_sessions.pop(cc_key, None)

                # 2) Active Antigravity (agy) session with live PTY -> ON sends /voice + CR, OFF sends F7
                agy_sess = AgentSessionInfo(tool="antigravity", session_id="agy-live", title="AGY Live", status="active")
                agy_key = "antigravity:agy-live"
                app._sessions_by_key[agy_key] = agy_sess
                app._selected_session_key = agy_key
                agy_pty = PtySession(agy_key, ["agy"], self.project_root, cols=80, rows=20)
                agy_pty.alive = True
                app.controller.pty_sessions[agy_key] = agy_pty
                agy_writes: list[str] = []
                with mock.patch.object(agy_pty, "write", side_effect=lambda d, **kw: (agy_writes.append(d), True)[1]):
                    app.action_toggle_voice_mode()
                    for _ in range(30):  # CR goes out on a 0.15s timer; poll instead of a fixed pause
                        if len(agy_writes) >= 2:
                            break
                        await pilot.pause(0.1)
                    self.assertEqual(agy_writes, ["/voice", "\r"])
                    agy_writes.clear()
                    app.action_toggle_voice_mode()
                    await pilot.pause(0.25)
                    self.assertEqual(agy_writes, ["\x1b[18~"])
                agy_pty.alive = False
                app.controller.pty_sessions.pop(agy_key, None)

                # 3) Speaking state transition updates button when finished and skips redundant refreshes
                app.controller.enable_voice(agy_key)
                app._last_action_btn_sig = None
                with mock.patch.object(type(app.controller.tts), "is_speaking", new_callable=mock.PropertyMock, return_value=True), \
                     mock.patch.object(type(app.controller.tts), "queue_size", new_callable=mock.PropertyMock, return_value=1):
                    app._update_agent_action_buttons()
                    self.assertEqual(str(btn_voice.label), "» Hablando (+1)")
                    sig_speaking = app._last_action_btn_sig
                    # Second tick with identical state does not mutate signature
                    app._update_agent_action_buttons()
                    self.assertEqual(app._last_action_btn_sig, sig_speaking)

                # Once speaking finishes, _tick_pty transitions label back to idle "Voz ON"
                app._tick_pty()
                self.assertEqual(str(btn_voice.label), "Voz ON")

        asyncio.run(_run())

    def test_agents_tab_filters_tasks_by_session_and_switches_views_and_voice_state(self):
        from textual.widgets import Button, DataTable, Input

        from dass_aos.telemetry import AgentTaskInfo
        from dass_aos.tui.app import AosTuiApp

        async def _exercise():
            app = AosTuiApp(
                project_root=self.project_root,
                interval=10.0,
                claude_home=self.claude_home,
                antigravity_home=self.agy_home,
            )
            async with app.run_test(size=(130, 42)) as pilot:
                await pilot.pause(0.25)
                for _ in range(40):
                    await pilot.pause(0.1)
                    if app.snapshot is not None and not app._refreshing:
                        break
                app._paused = True
                await pilot.press("3")
                await pilot.pause(0.15)

                skey = app._selected_session_key
                sess = app._sessions_by_key[skey]
                t_mine = AgentTaskInfo(
                    id="t-mine",
                    agent=sess.tool,
                    status="finished",
                    title="My Session Task",
                    session_id=sess.session_id,
                    started_at=1700000000.0,
                    updated_at=1700000030.0,
                    tail_lines=["done mine"],
                )
                t_other = AgentTaskInfo(
                    id="t-other",
                    agent="claude-code",
                    status="finished",
                    title="Other Session Task",
                    session_id="other-session-id-999",
                    started_at=1700000000.0,
                    updated_at=1700000020.0,
                    tail_lines=["done other"],
                )
                app._all_tasks = [t_mine, t_other]
                app._sync_tasks_table()
                await pilot.pause(0.1)

                # Default filter is by selected session
                self.assertEqual(app._tasks_filter_mode, "session")
                self.assertEqual(len(app._tasks_by_key), 1)
                self.assertIn("t-mine", next(iter(app._tasks_by_key)))

                # Switching filter to "all" shows both tasks
                app._set_tasks_filter("all")
                await pilot.pause(0.05)
                self.assertEqual(len(app._tasks_by_key), 2)
                self.assertTrue(app.query_one("#btn-tasks-filter-all", Button).has_class("-active"))

                # Switching back to "session" filters again
                app._set_tasks_filter("session")
                await pilot.pause(0.05)
                self.assertEqual(len(app._tasks_by_key), 1)

                # 2-column layout: tasks sit under sessions; no right log column, no duplicated graph/timeline
                self.assertEqual(app.query_one("#agents-tasks-box").parent.id, "agents-col-left")
                for gone in ("#agents-col-right", "#agents-log-box", "#agents-graph-box", "#agents-timeline-box", "#btn-view-log"):
                    self.assertEqual(len(app.query(gone)), 0, gone)
                self.assertTrue(app.query_one("#agents-activity-box").display)

                # Enter/click on a task opens its detail in a window
                app._open_task_detail()
                await pilot.pause(0.1)
                self.assertEqual(app.screen.__class__.__name__, "ZoomScreen")
                await pilot.press("escape")
                await pilot.pause(0.05)

                # /kill in the prompt routes to closing the terminal
                closed: list = []
                app.action_stop_agent_session = lambda: closed.append(True)  # type: ignore[method-assign]
                prompt_in = app.query_one("#agent-prompt-input", Input)
                prompt_in.value = "/kill"
                prompt_in.focus()
                await pilot.press("enter")
                await pilot.pause(0.05)
                self.assertEqual(closed, [True])
                del app.action_stop_agent_session

                # Voice button remains present and highlights when voice mode is toggled on
                btn_voice = app.query_one("#btn-agent-voice", Button)
                self.assertFalse(btn_voice.has_class("-voice-on"))
                app.action_toggle_voice_mode()
                await pilot.pause(0.05)
                self.assertTrue(btn_voice.has_class("-voice-on"))
                self.assertEqual(app.query_one("#agents-tasks-table", DataTable).row_count, 1)

        asyncio.run(_exercise())

    def test_attach_pty_validates_cli_installation_and_opens_install_modal_when_missing(self):
        from unittest import mock

        from dass_aos.tui.app import AosTuiApp, CliInstallScreen

        async def _exercise():
            app = AosTuiApp(
                project_root=self.project_root,
                interval=10.0,
                claude_home=self.claude_home,
                antigravity_home=self.agy_home,
            )
            async with app.run_test(size=(130, 40)) as pilot:
                for _ in range(40):
                    await pilot.pause(0.1)
                    if app.snapshot is not None:
                        break
                await pilot.press("3")
                await pilot.pause(0.15)
                with mock.patch("shutil.which", return_value=None):
                    info_ag = app.controller.check_cli_availability("antigravity")
                    self.assertFalse(info_ag["installed"])
                    self.assertIn("antigravity.google/cli/install", info_ag["install_display"])
                    self.assertIn("inicia sesión", info_ag["login_hint"].lower())

                    info_cc = app.controller.check_cli_availability("claude-code")
                    self.assertFalse(info_cc["installed"])
                    self.assertIn("claude.ai/install", info_cc["install_display"])

                    app.action_attach_agent_pty()
                    await pilot.pause(0.1)
                    self.assertIsInstance(app.screen, CliInstallScreen)
                    await pilot.press("escape")
                    await pilot.pause(0.05)
                    self.assertNotIsInstance(app.screen, CliInstallScreen)

        asyncio.run(_exercise())


@unittest.skipUnless(TEXTUAL_AVAILABLE, "optional `[tui]` dependency (textual) not installed")
class TestTuiFormatters(unittest.TestCase):
    def test_rate_limits_chip_and_card(self):
        from dass_aos.telemetry import TelemetrySnapshot
        from dass_aos.tui.widgets import format_kpi_tok_context, format_rate_limits_header

        now = 1_000_000.0
        snap = TelemetrySnapshot(timestamp=now, project_root=Path("."), status_report=None)
        self.assertEqual(format_rate_limits_header(snap, now).plain, "")
        self.assertIn("Costo", format_kpi_tok_context(snap, 30, now=now).plain)  # no data → legacy card
        # 5h window started 4h ago at 90% → exhausts before reset
        snap.rate_limits = {"five_hour": (90.0, now + 3600), "seven_day": (41.0, now + 86400)}
        self.assertEqual(format_rate_limits_header(snap, now).plain, "5h 90% ↻1h00  ·  7d 41%")
        self.assertNotIn("7d", format_rate_limits_header(snap, now, show_weekly=False).plain)
        card = format_kpi_tok_context(snap, 30, now=now).plain
        self.assertIn("5h", card)
        self.assertIn("7d", card)
        self.assertIn("Agota 5h", card)

    def test_markdown_diff_keeps_tables_renderable(self):
        from dass_aos.tui.widgets import markdown_diff

        doc = "# T\n\n| A | B |\n|---|---|\n| 1 | x |\n| 2 | y |\n| 3 | z |\n"
        diff = "@@ -6,1 +6,1 @@\n-| 2 | old |\n+| 2 | y |\n"
        md = markdown_diff(diff, doc)
        assert "| A | B |\n|---|---|" in md  # header injected for a mid-table hunk
        assert "| **+** 2 | y |" in md
        assert "~~old~~" in md

    def test_format_diff_lines_renders_gutter_inline_highlights_and_stats(self):
        from dass_aos.tui.widgets import diff_stats, format_diff_lines, format_git_commit_line

        sample = (
            "diff --git a/.aos/config.json b/.aos/config.json\n"
            "index 15f1228..85e3403 100644\n"
            "--- a/.aos/config.json\n"
            "+++ b/.aos/config.json\n"
            "@@ -1,4 +1,4 @@\n"
            " {\n"
            '-  "aos_version": "0.8.0",\n'
            '+  "aos_version": "0.9.0",\n'
            '   "client_generator": "generic"\n'
        )
        self.assertEqual(diff_stats(sample), (1, 1, 1))
        rendered = list(format_diff_lines(sample))
        plains = [r.plain for r in rendered]
        # Boilerplate headers stripped; clean hunk header and dual line numbers shown
        self.assertFalse(any("diff --git" in p for p in plains))
        self.assertTrue(any("Línea 1" in p for p in plains))
        del_line = next(r for r in rendered if "0.8.0" in r.plain)
        add_line = next(r for r in rendered if "0.9.0" in r.plain)
        self.assertIn("2", del_line.plain)
        self.assertIn("2", add_line.plain)
        # Intra-line highlight span present on the changed character ("8" -> "9")
        self.assertTrue(any("#5c1d24" in str(sp.style) for sp in del_line.spans))
        self.assertTrue(any("#14533c" in str(sp.style) for sp in add_line.spans))

        commit = format_git_commit_line("f11c441 feat(tui): add PTY")
        self.assertIn("f11c441", commit.plain)
        self.assertTrue(any("#d9b15f" in str(sp.style) for sp in commit.spans))

    def test_diff_renderer_is_resilient_to_conflicts_binaries_renames_untracked_and_broken_md(self):
        import time

        from dass_aos.tui.widgets import (
            classify_diff_kind,
            diff_stats,
            format_diff_lines,
            markdown_diff,
            should_render_markdown_diff,
        )

        # 1. Untracked new file gets numeric green gutter + accurate stats + skips markdown_diff
        untracked_md = "=== ARCHIVO NUEVO (untracked) ===\n+# Hola\n+Mundo\n"
        self.assertEqual(diff_stats(untracked_md), (2, 0, 0))
        self.assertEqual(classify_diff_kind(untracked_md, "??"), "nuevo")
        self.assertIsNone(should_render_markdown_diff("nuevo.md", untracked_md, Path(".")))
        rendered_new = [r.plain for r in format_diff_lines(untracked_md)]
        self.assertTrue(any("ARCHIVO NUEVO" in p for p in rendered_new))
        self.assertTrue(any("1 │ + # Hola" in p for p in rendered_new))

        # 2. Merge conflict combined diff (`@@@ ... @@@`)
        conflict_diff = (
            "diff --cc app.py\n"
            "@@@ -1,3 -1,3 +1,7 @@@\n"
            "  def f():\n"
            "++<<<<<<< HEAD\n"
            "+     return 1\n"
            "++=======\n"
            " +    return 2\n"
            "++>>>>>>> feat\n"
            "  # end\n"
        )
        added, removed, hunks = diff_stats(conflict_diff)
        self.assertEqual(hunks, 1)
        self.assertGreaterEqual(added, 3)
        self.assertEqual(classify_diff_kind(conflict_diff, "UU"), "conflicto")
        rendered_conflict = [r.plain for r in format_diff_lines(conflict_diff)]
        self.assertTrue(any("CONFLICTO" in p for p in rendered_conflict))
        self.assertTrue(any("<<<<<<<" in p for p in rendered_conflict))

        # 3. Binary, mode-only, rename-only, submodule diffs
        bin_diff = "diff --git a/img.png b/img.png\nBinary files a/img.png and b/img.png differ\n"
        self.assertEqual(classify_diff_kind(bin_diff), "binario")
        self.assertTrue(any("Binary files" in r.plain for r in format_diff_lines(bin_diff)))

        ren_diff = "diff --git a/a.py b/b.py\nsimilarity index 100%\nrename from a.py\nrename to b.py\n"
        self.assertEqual(classify_diff_kind(ren_diff, "R "), "renombrado")
        self.assertTrue(any("rename from a.py" in r.plain for r in format_diff_lines(ren_diff)))

        sub_diff = "diff --git a/vendor b/vendor\nindex 111..222 160000\n--- a/vendor\n+++ b/vendor\n@@ -1 +1 @@\n-Subproject commit 111\n+Subproject commit 222\n"
        self.assertEqual(classify_diff_kind(sub_diff), "submódulo")

        # 4. Huge minified single-line replacement stays fast (bypasses O(N*M) SequenceMatcher)
        huge_old = "a" * 3000 + "OLD" + "b" * 3000
        huge_new = "a" * 3000 + "NEW" + "b" * 3000
        huge_diff = f"@@ -1,1 +1,1 @@\n-{huge_old}\n+{huge_new}\n"
        t0 = time.monotonic()
        huge_rendered = list(format_diff_lines(huge_diff))
        self.assertLess(time.monotonic() - t0, 0.5)
        self.assertEqual(len(huge_rendered), 3)

        # 5. Control chars / tabs sanitized without breaking gutter
        ctrl_diff = "@@ -1,1 +1,1 @@\n-\told\x07\r\n+\tnew\x00\r\n"
        ctrl_plains = [r.plain for r in format_diff_lines(ctrl_diff)]
        self.assertTrue(all("\x07" not in p and "\x00" not in p and "\r" not in p for p in ctrl_plains))

        # 6. markdown_diff survives out-of-bounds line numbers & preserves fenced code blocks
        oob_diff = "@@ -1,3 +0,0 @@\n-| a | b |\n@@ -99,1 +99,1 @@\n-| c | d |\n+| c | e |\n"
        md_oob = markdown_diff(oob_diff, "corto\n")
        self.assertIn("Línea 0", md_oob)
        self.assertIn("Línea 99", md_oob)

        fence_doc = "# Code\n\n```python\nx = 1\ny = 2\n```\n"
        fence_diff = "@@ -4,2 +4,2 @@\n-x = 1\n+x = 2\n y = 2\n"
        md_fence = markdown_diff(fence_diff, fence_doc)
        self.assertIn("```", md_fence)
        self.assertNotIn("**+** x = 2", md_fence)
        self.assertIn("+ x = 2", md_fence)

    def test_polyglot_syntax_highlighting_gutter_soft_wrap_and_base64_compaction(self):
        from dass_aos.telemetry import _binary_category, _compact_base64_in_line
        from dass_aos.tui.widgets import detect_diff_language, format_diff_lines

        # 1. Language detection across major software, DevOps, and AI/ML formats
        expected_langs = {
            "app/main.py": "Python",
            "ui/Card.tsx": "TypeScript TSX",
            "cmd/server.go": "Go",
            "src/lib.rs": "Rust",
            "infra/Dockerfile": "Dockerfile",
            "infra/Dockerfile.prod": "Dockerfile",
            "infra/main.tf": "Terraform",
            "Makefile": "Makefile",
            "db/schema.sql": "SQL",
            "ml/eval.ipynb": "Jupyter Notebook",
            "ml/train.jsonl": "JSONL",
            "ml/kernel.cu": "CUDA",
            "docs/agent.md": "Markdown",
            "api/events.proto": "Protobuf",
            "config/.env.local": "Env",
            "scripts/run.ps1": "PowerShell",
        }
        for path, expected in expected_langs.items():
            self.assertEqual(detect_diff_language(path), expected, f"Mismatch for {path}")

        # 2. Binary categorization for AI/ML and software binaries
        self.assertEqual(_binary_category(Path("model.safetensors")), "Modelo IA / Pesos")
        self.assertEqual(_binary_category(Path("llama.gguf")), "Modelo IA / GGUF")
        self.assertEqual(_binary_category(Path("train.parquet")), "Dataset / Parquet")
        self.assertEqual(_binary_category(Path("app.sqlite3")), "Base de datos SQLite")
        self.assertEqual(_binary_category(Path("logo.png")), "Imagen PNG")

        # 3. Base64 blob compaction for .ipynb / SVG / JSON
        blob_line = '+        "image/png": "' + ("A" * 500) + '"'
        compacted = _compact_base64_in_line(blob_line)
        self.assertIn("base64 omitido: 500 chars", compacted)
        self.assertLess(len(compacted), 100)

        # 4. Syntax highlighting + gutter-aware soft-wrap on long Python & Markdown lines
        py_diff = (
            "@@ -1,1 +1,1 @@\n"
            "-def score(tokens: int, rate: float = 0.003) -> float:\n"
            "+def score(tokens: int, rate: float = 0.0025, cached: int = 0) -> float:\n"
        )
        wrapped = list(format_diff_lines(py_diff, rel_path="service.py", max_width=52))
        plains = [r.plain for r in wrapped]
        # Every rendered line respects max_width (no right-edge truncation!) and uses continuation gutter `↪`
        self.assertTrue(any("↪" in p for p in plains))
        self.assertTrue(all(len(p) <= 56 for p in plains))
        # Syntax keyword color (#c4b5fd for `def`) AND intra-line highlight (#14533c) both present
        all_styles = [str(sp.style) for r in wrapped for sp in r.spans]
        self.assertTrue(any("#c4b5fd" in st for st in all_styles))
        self.assertTrue(any("#14533c" in st for st in all_styles))


    def test_format_output_line_colors_plain_output_and_keeps_ansi(self):
        from dass_aos.tui.widgets import format_output_line

        passed = format_output_line("  ✓ PASSED   LINT   exitoso")
        assert any("#34d399" in str(s.style) for s in passed.spans)
        failed = format_output_line("  ✗ FAILED   TEST")
        assert any("#c46a6a" in str(s.style) for s in failed.spans)
        ansi = format_output_line("\x1b[31mred\x1b[0m")
        assert ansi.plain == "red" and all("#" not in str(s.style) for s in ansi.spans)

    def test_format_task_datetime_and_enriched_session_summary(self):
        from dass_aos.telemetry import AgentSessionInfo, AgentTaskInfo
        from dass_aos.tui.widgets import (
            format_session_detail_summary,
            format_task_datetime,
            format_task_log_header,
        )

        # 2026-11-18 10:00:00 local-independent check
        task = AgentTaskInfo(
            id="task-42",
            agent="claude-code",
            status="finished",
            title="Audit security",
            started_at=1795000000.0,
            updated_at=1795000045.0,
            kind="subagent",
        )
        dt_str = format_task_datetime(task.started_at, task.updated_at)
        self.assertRegex(dt_str, r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}")
        self.assertIn("45s", dt_str)

        hdr = format_task_log_header(task)
        self.assertIn("task-42", hdr)
        self.assertIn("→", hdr)
        self.assertIn("45s", hdr)

        sess = AgentSessionInfo(
            tool="claude-code",
            session_id="sess-99",
            title="Refactor Auth",
            status="pending",
            pending_reason="Pregunta: ¿Aprobamos migración?",
            subagents=["reviewer: security"],
            workflows=["Workflow: deploy.js", "Skill: phased-delivery"],
            touched_files=["dass_aos/telemetry.py", "dass_aos/tui/app.py"],
            voice_active=True,
        )
        summary = format_session_detail_summary(sess).plain
        self.assertIn("PENDING", summary.upper())
        self.assertIn("¿Aprobamos migración?", summary)
        self.assertIn("deploy.js", summary)
        self.assertIn("dass_aos/telemetry.py", summary)
        self.assertIn("VOZ", summary.upper())


class TestTuiControllerAndAlerts(unittest.TestCase):
    def test_clean_speech_text_strips_code_blocks_and_diffs_for_tts(self):
        from dass_aos.tui.controller import clean_speech_text

        raw = (
            "He revisado el módulo.\n"
            "```python\ndef foo():\n    return 42\n```\n"
            "@@ -1,3 +1,3 @@\n-old line\n+new line\n"
            "¿Quieres que aplique el cambio en [app.py](file:///c:/repo/app.py)?"
        )
        cleaned = clean_speech_text(raw)
        self.assertIn("He revisado el módulo.", cleaned)
        self.assertIn("¿Quieres que aplique el cambio en app.py?", cleaned)
        self.assertNotIn("def foo", cleaned)
        self.assertNotIn("@@", cleaned)
        self.assertNotIn("+new line", cleaned)

    def test_alert_dispatcher_fires_once_on_pending_transition_and_respects_mute(self):
        from unittest import mock

        from dass_aos.telemetry import AgentSessionInfo
        from dass_aos.tui.controller import AlertDispatcher

        dispatcher = AlertDispatcher(muted=False)
        s_running = AgentSessionInfo(tool="claude-code", session_id="s1", title="Build", status="running")
        s_pending = AgentSessionInfo(
            tool="claude-code",
            session_id="s1",
            title="Build",
            status="pending",
            pending_reason="Pregunta: ¿Usamos caché?",
        )

        with mock.patch.object(dispatcher, "play_sound") as m_sound, mock.patch.object(
            dispatcher, "send_os_toast"
        ) as m_toast:
            # Running -> no alert
            self.assertEqual(dispatcher.process_sessions([s_running]), [])
            m_sound.assert_not_called()

            # Transition to pending -> fires sound + toast once
            triggered = dispatcher.process_sessions([s_pending])
            self.assertEqual(len(triggered), 1)
            m_sound.assert_called_once()
            m_toast.assert_called_once()

            # Same pending reason on next tick -> no duplicate sound/toast
            self.assertEqual(dispatcher.process_sessions([s_pending]), [])
            self.assertEqual(m_sound.call_count, 1)

            # Mute suppresses sound and OS toast on a new pending session
            dispatcher.muted = True
            s_pending_2 = AgentSessionInfo(
                tool="antigravity",
                session_id="s2",
                title="Audit",
                status="pending",
                pending_reason="Feedback requerido",
            )
            triggered2 = dispatcher.process_sessions([s_pending_2])
            self.assertEqual(len(triggered2), 1)
            self.assertEqual(m_sound.call_count, 1)
            self.assertEqual(m_toast.call_count, 1)

    def test_session_controller_builds_herdr_commands_and_manages_voice_tts(self):
        from unittest import mock

        from dass_aos.telemetry import AgentSessionInfo
        from dass_aos.tui.controller import SessionController, TTSManager

        tts = TTSManager()
        ctrl = SessionController(project_root=Path("."), tts=tts)

        cmd_resume = ctrl.build_prompt_command(
            tool="claude-code",
            prompt="Continúa con la Fase 3",
            session_id="sess-123",
            resume=True,
        )
        self.assertEqual(cmd_resume[:3], ["claude", "--resume", "sess-123"])
        self.assertIn("Continúa con la Fase 3", cmd_resume)
        self.assertIn("stream-json", cmd_resume)

        cmd_new = ctrl.build_prompt_command(
            tool="claude-code",
            prompt="Audita seguridad",
            session_id="sess-new-id",
            session_name="sec-audit",
            resume=False,
        )
        self.assertIn("--session-id", cmd_new)
        self.assertIn("-n", cmd_new)
        self.assertIn("sec-audit", cmd_new)

        # Voice mode synchronization: when session has voice_active and new assistant text arrives, TTS speaks it
        ctrl.enable_voice("claude-code:sess-123")
        sess = AgentSessionInfo(
            tool="claude-code",
            session_id="sess-123",
            title="Voice Sess",
            status="active",
            voice_active=True,
            last_assistant_text="Listo, terminé la revisión. ¿Seguimos?",
        )
        with mock.patch.object(tts, "speak", return_value=True) as m_speak:
            ctrl.sync_voice_sessions([sess])
            m_speak.assert_called_once_with("Listo, terminé la revisión. ¿Seguimos?")
            # Calling again with identical text does not repeat speech
            ctrl.sync_voice_sessions([sess])
            self.assertEqual(m_speak.call_count, 1)

    def test_vt_screen_parses_ansi_truecolor_cursor_and_osc_titles(self):
        from dass_aos.tui.pty_terminal import VtScreen

        scr = VtScreen(cols=60, rows=10)
        scr.feed(
            "\x1b]0;⠋ Claude Code\x1b\\"
            "\x1b[2J\x1b[H\x1b[2 q\x1b[!p\x1b[?2004h"
            "\x1b[1;38;2;217;177;95mClaude Code v2.1\x1b[0m\r\n"
            "Read(dass_aos/tui/app.py)\r\n"
            "\x1b[32m+ linea nueva\x1b[0m"
        )
        self.assertEqual(scr.osc_title, "⠋ Claude Code")
        plain = scr.plain_text()
        self.assertIn("Claude Code v2.1", plain)
        self.assertIn("Read(dass_aos/tui/app.py)", plain)
        self.assertIn("+ linea nueva", plain)
        self.assertNotIn("[2 q", plain)
        self.assertNotIn("[!p", plain)
        rich_txt = scr.render_rich(show_cursor=True)
        self.assertTrue(any("#d9b15f" in str(sp.style).lower() for sp in rich_txt.spans))

    def test_detect_terminal_agent_state_matches_herdr_rules(self):
        from dass_aos.tui.pty_terminal import VtScreen, detect_terminal_agent_state

        scr = VtScreen(cols=70, rows=12)
        # 1. Working via spinner in OSC title or footer
        scr.feed("\x1b]0;⠋ Working\x07\x1b[2J\x1b[H⠋ Reading files… (3s · esc to interrupt)")
        st, reason = detect_terminal_agent_state(scr)
        self.assertEqual(st, "running")

        # 2. Blocked / Pending via Claude permission prompt
        scr.feed(
            "\x1b]0;✳ Claude\x07\x1b[2J\x1b[H"
            "Bash command: rm -rf dist\r\n"
            "Do you want to proceed?\r\n"
            "❯ 1. Yes\r\n"
            "  2. No\r\n"
            "Enter to confirm · Esc to cancel"
        )
        st2, reason2 = detect_terminal_agent_state(scr)
        self.assertEqual(st2, "pending")
        self.assertTrue(reason2)

        # 3. Blocked via Antigravity question footer
        scr.feed("\x1b[2J\x1b[H¿Qué opción prefieres?\r\n↑/↓ Navigate · enter Select · esc Skip")
        st3, reason3 = detect_terminal_agent_state(scr)
        self.assertEqual(st3, "pending")

        # 4. Idle at prompt box
        scr.feed("\x1b[2J\x1b[HDone.\r\n❯ ")
        st4, _ = detect_terminal_agent_state(scr)
        self.assertEqual(st4, "idle")

    def test_pty_process_spawns_reads_and_writes_interactively(self):
        import sys
        import time

        from dass_aos.tui.pty_terminal import PtySession

        cmd = [
            sys.executable,
            "-u",
            "-c",
            "import sys; line = sys.stdin.readline().strip(); print('PTY_ECHO:' + line, flush=True)",
        ]
        pty_sess = PtySession(session_key="test:pty", command=cmd, cwd=Path("."), cols=80, rows=20)
        pty_sess.start()
        try:
            time.sleep(0.2)
            pty_sess.write("HOLA_HERDR\r\n")
            deadline = time.time() + 4.0
            while time.time() < deadline:
                pty_sess.poll_output()
                if "PTY_ECHO:HOLA_HERDR" in pty_sess.screen.plain_text():
                    break
                time.sleep(0.1)
            self.assertIn("PTY_ECHO:HOLA_HERDR", pty_sess.screen.plain_text())
            # Wait briefly for short-lived process to finish and verify alive transitions to False (H4)
            for _ in range(25):
                pty_sess.poll_output()
                if not pty_sess.alive:
                    break
                time.sleep(0.05)
            self.assertFalse(pty_sess.alive)
        finally:
            pty_sess.stop()

    @unittest.skipUnless(TEXTUAL_AVAILABLE, "optional `[tui]` dependency (textual) not installed")
    def test_subagent_graph_view_renders_topology_and_interactions(self):
        from dass_aos.telemetry import AgentActivityItem, AgentSessionInfo, AgentTaskInfo
        from dass_aos.tui.widgets import format_subagent_graph

        parent = AgentSessionInfo(
            tool="antigravity",
            session_id="95938c9c-f573-4376-968e-17a4eb18fe97",
            title="ejecuta la revisino adversarial",
            status="active",
            subagents=[
                "R1 Risk Reviewer",
                "R2 Resilience Reviewer",
                "4R Findings Adversarial Verifier",
            ],
            workflows=["Skill:adversarial-review"],
            activities=[
                AgentActivityItem("10:49:10", "antigravity", "tool", "subagent: R1 Risk Reviewer"),
                AgentActivityItem("10:49:12", "antigravity", "tool", "subagent: R2 Resilience Reviewer"),
                AgentActivityItem("10:51:00", "antigravity", "tool", "send_message -> 22fb6c20: Reporta hallazgos"),
                AgentActivityItem("10:54:00", "antigravity", "tool", "subagent: 4R Findings Adversarial Verifier"),
            ],
        )
        tasks = [
            AgentTaskInfo(
                id="sub-r1",
                agent="antigravity",
                status="finished",
                title="reviewer: R1 Risk Reviewer",
                session_id=parent.session_id,
                started_at=1700000000.0,
                updated_at=1700000042.0,
                tail_lines=["[reviewer] R1 Risk Reviewer — CONFIRMADO H2, H5"],
                kind="subagent",
                agent_type="reviewer",
            ),
            AgentTaskInfo(
                id="sub-r2",
                agent="antigravity",
                status="running",
                title="reviewer: R2 Resilience Reviewer",
                session_id=parent.session_id,
                started_at=1700000010.0,
                updated_at=1700000030.0,
                tail_lines=["[reviewer] R2 Resilience Reviewer — Auditando pty_terminal.py"],
                kind="subagent",
                agent_type="reviewer",
            ),
        ]

        other_sess = AgentSessionInfo(
            tool="claude-code",
            session_id="other-999",
            title="otra sesion externa",
            status="idle",
            subagents=["OtroSub"],
            workflows=["OtroWorkflow"],
        )
        graph_txt = format_subagent_graph(parent, all_sessions=[parent, other_sess], all_tasks=tasks)
        plain = graph_txt.plain
        self.assertIn("PIPELINE", plain)
        self.assertIn("SUBAGENTES (3)", plain)
        self.assertIn("R1 Risk Reviewer", plain)
        self.assertIn("R2 Resilience", plain)
        self.assertIn("4R Findings", plain)
        self.assertIn("send_message", plain)
        self.assertIn("├─►", plain)
        self.assertNotIn("otra sesion externa", plain)
        self.assertNotIn("OtroWorkflow", plain)

        inline_sess = AgentSessionInfo(
            tool="antigravity",
            session_id="inline-1",
            title="sesion inline",
            status="active",
            touched_files=["dass_aos/tui/app.py"],
        )
        inline_plain = format_subagent_graph(inline_sess, all_sessions=[inline_sess, other_sess], all_tasks=[]).plain
        self.assertIn("Sin subagentes delegados", inline_plain)
        self.assertNotIn("Archivos tocados", inline_plain)
        self.assertNotIn("app.py", inline_plain)
        self.assertNotIn("otra sesion externa", inline_plain)

    def test_session_controller_builds_agy_commands_and_detects_agy_tui_states(self):
        import tempfile
        from unittest import mock

        from dass_aos.telemetry import AgentSessionInfo
        from dass_aos.tui.controller import SessionController
        from dass_aos.tui.pty_terminal import VtScreen, detect_terminal_agent_state

        with tempfile.TemporaryDirectory() as td:
            cli_home = Path(td) / "antigravity-cli"
            (cli_home / "conversations").mkdir(parents=True)
            cli_sid = "a1860ee7-4b3f-405f-a104-b97d9476cb98"
            (cli_home / "conversations" / f"{cli_sid}.db").write_bytes(b"")

            ctrl = SessionController(project_root=Path(td), antigravity_cli_home=cli_home)
            with mock.patch("shutil.which", return_value="agy"):
                # 1. Native CLI session -> `agy --conversation <id>`
                s_cli = AgentSessionInfo(
                    tool="antigravity",
                    session_id=cli_sid,
                    title="CLI test",
                    status="idle",
                    cwd=td,
                    meta="1 task(s) · agy-cli",
                )
                self.assertEqual(
                    ctrl.build_interactive_cli_command(s_cli),
                    ["agy", "--conversation", cli_sid],
                )

                # 2. Brand-new session from TUI -> bare `agy`
                s_new = ctrl.create_named_session("agy-fresh", tool="antigravity")
                self.assertEqual(ctrl.build_interactive_cli_command(s_new), ["agy"])

                # 3. IDE-only session -> launches `agy` (and open_or_attach_pty drives `/resume` -> `Other` import)
                s_ide = AgentSessionInfo(
                    tool="antigravity",
                    session_id="44a73571-7925-4d79-81d7-ad6411457dfd",
                    title="En planes del aos",
                    status="idle",
                    cwd=td,
                    meta="1 task(s) · agy-ide",
                    summary_title="Antigravity Native Adaptation Verification",
                )
                self.assertTrue(ctrl.needs_agy_ide_import(s_ide))
                self.assertEqual(ctrl.build_interactive_cli_command(s_ide), ["agy"])

                # 4. Non-interactive prompt command for agy CLI
                pcmd = ctrl.build_prompt_command("antigravity", "hola", session_id=cli_sid, resume=True)
                self.assertEqual(
                    pcmd,
                    ["agy", "--conversation", cli_sid, "-p", "hola", "--output-format", "stream-json"],
                )

        # 5. Antigravity CLI 1.5.11 real TUI screens detection
        scr = VtScreen(cols=100, rows=20)
        scr.feed("\x1b[2J\x1b[HWelcome to the Antigravity CLI.\r\n ⣷  Signing in...")
        self.assertEqual(detect_terminal_agent_state(scr)[0], "running")

        scr.feed("\x1b[2J\x1b[H> Verific… [Import this conversation? (y/n)]  35 steps")
        st_imp, reason_imp = detect_terminal_agent_state(scr)
        self.assertEqual(st_imp, "pending")
        self.assertIn("Import", reason_imp)

        scr.feed("\x1b[2J\x1b[H> Auto mode: edits & safe commands auto-approved\r\n? for shortcuts")
        self.assertEqual(detect_terminal_agent_state(scr)[0], "idle")

    def test_vt_screen_scrollback_and_widget_scroll_interaction(self):
        from unittest import mock
        from dass_aos.tui.pty_terminal import AgentTerminalWidget, PtySession, VtScreen

        scr = VtScreen(cols=50, rows=6)
        for i in range(1, 16):
            scr.feed(f"\x1b[36mLINEA_{i:02d}\x1b[0m\r\n")
        self.assertGreaterEqual(len(scr.scrollback), 9)
        self.assertNotIn("LINEA_01", scr.render_rich().plain)

        # Scroll up into scrollback preserving colors
        self.assertTrue(scr.scroll_view(10))
        self.assertGreater(scr.scroll_offset, 0)
        scrolled_rich = scr.render_rich(show_cursor=True)
        self.assertIn("LINEA_01", scrolled_rich.plain)
        self.assertTrue(any("#38bdf8" in str(sp.style).lower() for sp in scrolled_rich.spans))

        # Scroll back to bottom
        scr.reset_scroll()
        self.assertEqual(scr.scroll_offset, 0)
        self.assertIn("LINEA_15", scr.render_rich().plain)

        # Verify alt-screen + mouse wheel forwarding via AgentTerminalWidget
        widget = AgentTerminalWidget("")
        fake_pty = PtySession("t:scroll", ["cmd"], Path("."), cols=60, rows=8)
        fake_pty.alive = True
        fake_pty.screen.feed("\x1b[?1049h\x1b[?1000hClaude chat")
        self.assertTrue(fake_pty.screen.alt_screen)
        widget.pty_session = fake_pty
        with mock.patch.object(fake_pty, "write", return_value=True) as m_write:
            widget._handle_mouse_scroll(-1)  # scroll up
            m_write.assert_called_with("\x1b[5~", mark_user=True)
            widget._handle_mouse_scroll(1)  # scroll down
            m_write.assert_called_with("\x1b[6~", mark_user=True)

    def test_voice_state_last_toggle_wins_and_space_hold_latches(self):
        from unittest import mock
        from dass_aos.telemetry import _voice_state_from_text
        from dass_aos.tui.controller import SessionController
        from dass_aos.telemetry import AgentSessionInfo
        from dass_aos.tui.pty_terminal import AgentTerminalWidget, PtySession

        on = "<local-command-stdout>Turned on voice mode (hold). Hold space to record.</local-command-stdout>"
        off = "<local-command-stdout>Turned off voice mode</local-command-stdout>"
        self.assertTrue(_voice_state_from_text(on, False))
        self.assertFalse(_voice_state_from_text(on + off, True))
        self.assertTrue(_voice_state_from_text("<command-name>/voice</command-name>", True))  # no stdout → unchanged

        # `/voice` typed in the CLI after a button opt-out is followed again
        ctrl = SessionController(project_root=Path("."))
        s = AgentSessionInfo(tool="claude-code", session_id="v1", title="V", status="active", voice_active=True)
        with mock.patch.object(ctrl.tts, "speak", return_value=True):
            ctrl.sync_voice_sessions([s])
            ctrl.toggle_voice("claude-code:v1", currently_active=True)
            s.voice_active = False
            ctrl.sync_voice_sessions([s])
            self.assertFalse(ctrl.is_voice_enabled("claude-code:v1", telemetry_voice_active=False))
            s.voice_active = True
            ctrl.sync_voice_sessions([s])
            self.assertTrue(ctrl.is_voice_enabled("claude-code:v1", telemetry_voice_active=True))

        # Holding space ≥ 3 s latches listening; a fresh press releases it
        widget = AgentTerminalWidget("")
        widget.pty_session = PtySession("t:voice", ["cmd"], Path("."))
        widget.pty_session.alive = True
        fake_app = mock.Mock()
        fake_app.voice_hold_latch_allowed.return_value = True
        clock = [100.0]
        with mock.patch.object(AgentTerminalWidget, "app", fake_app), \
             mock.patch("dass_aos.tui.pty_terminal.time.monotonic", side_effect=lambda: clock[0]), \
             mock.patch.object(widget, "set_interval", return_value=mock.Mock()):
            self.assertFalse(widget._handle_space_hold())  # first press is typed
            while clock[0] < 103.0:
                clock[0] += 0.03
                widget._handle_space_hold()
            self.assertTrue(widget._voice_latched())
            clock[0] += 0.03
            self.assertTrue(widget._handle_space_hold())  # still held → swallowed
            self.assertTrue(widget._voice_latched())
            clock[0] += 2.0
            self.assertTrue(widget._handle_space_hold())  # new press → release
            self.assertFalse(widget._voice_latched())

    def test_vt_screen_ignores_private_csi_prefixes_and_handles_rep_and_wide_chars(self):
        from dass_aos.tui.pty_terminal import VtScreen

        scr = VtScreen(cols=60, rows=12)
        scr.feed("\x1b[1;1HHEADER\x1b[9;1H> ")
        self.assertEqual((scr.cursor_row, scr.cursor_col), (8, 2))

        # Kitty keyboard protocol (`>1u`, `<u`, `=1;1u`) and modifyOtherKeys (`>4;2m`)
        # MUST NOT trigger CSI `u` (restore cursor -> 0,0) or SGR underline/dim.
        scr.feed("\x1b[>1u\x1b[<u\x1b[=1;1u\x1b[>4;2mmuev")
        self.assertEqual((scr.cursor_row, scr.cursor_col), (8, 6))
        self.assertFalse(scr._cur_style.underline)
        self.assertFalse(scr._cur_style.dim)
        row0 = "".join(c.char for c in scr.grid[0]).rstrip()
        row8 = "".join(c.char for c in scr.grid[8]).rstrip()
        self.assertEqual(row0, "HEADER")
        self.assertEqual(row8, "> muev")

        # CSI `b` (REP) and DCS/APC sequences and wide chars
        scr.feed("\x1b[3;1H-\x1b[4b\x1bPignored\x1b\\OK\x1b[4;1H🚀A")
        self.assertEqual("".join(c.char for c in scr.grid[2]).rstrip(), "-----OK")
        self.assertEqual("".join(c.char for c in scr.grid[3]).rstrip(), "🚀A")
        self.assertEqual(scr.cursor_col, 3)

    def test_vt_screen_decawm_delayed_wrap_reflow_sync_output_and_split_utf8(self):
        from dass_aos.tui.pty_terminal import VtScreen

        # 1) DECAWM delayed wrap: writing up to rightmost column keeps cursor at cols-1 (never cols)
        # so subsequent CUU/CUB/EL from ConPTY differential spinner redraws never drift or overlap user text
        scr = VtScreen(cols=20, rows=6)
        scr.feed("\x1b[1;1H⠿ Working...\r\n> hola mundo\r\n" + ("─" * 20) + "\r\nesc  auto · Neon · H")
        self.assertEqual((scr.cursor_row, scr.cursor_col), (3, 19))
        self.assertTrue(scr._pending_wrap)
        # Differential spinner update moving UP 3 rows + `\r` + `CSI K` must overwrite row 0 cleanly, NOT scroll/shift
        scr.feed("\x1b[?2026h\x1b[3A\r⠿ Running cmd...\x1b[K\x1b[3B\x1b[?2026l")
        self.assertFalse(scr.sync_update)
        self.assertEqual("".join(c.char for c in scr.grid[0]).rstrip(), "⠿ Running cmd...")
        self.assertEqual("".join(c.char for c in scr.grid[1]).rstrip(), "> hola mundo")
        self.assertEqual("".join(c.char for c in scr.grid[2]).rstrip(), "─" * 20)
        self.assertEqual("".join(c.char for c in scr.grid[3]).rstrip(), "esc  auto · Neon · H")

        # 2) Main-buffer reflow (`alt_screen=False`, like `agy` CLI) across shrink -> grow (`ZoomScreen` round-trip)
        reflow_scr = VtScreen(cols=50, rows=8)
        long_msg = "• Edited 5 files (app.py, widgets.py, pty_terminal.py)"  # 54 chars -> wraps at 50
        reflow_scr.feed(long_msg + "\r\n> prompt activo")
        # Shrink to 26 cols and grow back to 60 cols: zero characters lost or duplicated
        reflow_scr.resize(26, 6)
        reflow_scr.resize(60, 8)
        plain_after = reflow_scr.plain_text()
        self.assertIn(long_msg, plain_after)
        self.assertIn("> prompt activo", plain_after)

        # 3) Multi-byte UTF-8 (`⠿` = \xe2\xa0\xbf, `─` = \xe2\x94\x80) split across os.read byte chunks
        utf_scr = VtScreen(cols=30, rows=6)
        raw_bytes = "⠿ Ejecutando ─ OK".encode("utf-8")
        for b in (raw_bytes[:2], raw_bytes[2:16], raw_bytes[16:17], raw_bytes[17:]):
            utf_scr.feed(b)
        self.assertEqual("".join(c.char for c in utf_scr.grid[0]).rstrip(), "⠿ Ejecutando ─ OK")
        self.assertNotIn("\ufffd", utf_scr.plain_text())

    def test_tts_manager_queues_responses_in_fifo_order_and_respects_opt_out(self):
        from unittest import mock
        from dass_aos.telemetry import AgentSessionInfo
        from dass_aos.tui.controller import SessionController, TTSManager

        class _FakeProc:
            def __init__(self, text: str) -> None:
                self.text = text
                self.rc = None
                self.terminated = False

            def poll(self):
                return self.rc

            def wait(self):
                # Do not finish automatically in background thread during deterministic unit test
                while self.rc is None:
                    import time
                    time.sleep(0.01)
                return self.rc

            def terminate(self):
                self.terminated = True
                self.rc = -15

        spawned: list[_FakeProc] = []
        tts = TTSManager()

        def _fake_spawn(cleaned: str):
            p = _FakeProc(cleaned)
            spawned.append(p)
            return p

        with mock.patch.object(tts, "_spawn_process", side_effect=_fake_spawn):
            self.assertTrue(tts.speak("Primera respuesta"))
            self.assertTrue(tts.speak("Segunda respuesta"))
            self.assertTrue(tts.speak("Tercera respuesta"))
            # Only the first process runs immediately; the other two are queued in FIFO order
            self.assertEqual([p.text for p in spawned], ["Primera respuesta"])
            self.assertEqual(tts.queue_size, 2)
            self.assertTrue(tts.is_speaking)

            # Finish #1 -> #2 starts next
            spawned[0].rc = 0
            tts.poll()
            self.assertEqual([p.text for p in spawned], ["Primera respuesta", "Segunda respuesta"])
            self.assertEqual(tts.queue_size, 1)

            # Finish #2 -> #3 starts next
            spawned[1].rc = 0
            tts.poll()
            self.assertEqual(
                [p.text for p in spawned],
                ["Primera respuesta", "Segunda respuesta", "Tercera respuesta"],
            )
            self.assertEqual(tts.queue_size, 0)

            # Finish #3 -> no longer speaking
            spawned[2].rc = 0
            self.assertFalse(tts.poll())
            self.assertFalse(tts.is_speaking)

            # Stop clears pending queue and terminates active utterance
            tts.speak("Cuarta")
            tts.speak("Quinta")
            self.assertTrue(tts.stop())
            self.assertTrue(spawned[3].terminated)
            self.assertEqual(tts.queue_size, 0)
            self.assertFalse(tts.is_speaking)

        # SessionController enqueues all voice sessions in order & respects manual opt-out
        ctrl = SessionController(project_root=Path("."), tts=tts)
        s1 = AgentSessionInfo(tool="claude-code", session_id="c1", title="CC", status="active", voice_active=True, last_assistant_text="Hola desde CC")
        s2 = AgentSessionInfo(tool="antigravity", session_id="a1", title="AGY", status="active", voice_active=True, last_assistant_text="Hola desde AGY")
        with mock.patch.object(tts, "speak", return_value=True) as m_speak:
            ctrl.sync_voice_sessions([s1, s2])
            self.assertEqual(
                [call.args[0] for call in m_speak.call_args_list],
                ["Hola desde CC", "Hola desde AGY"],
            )
            # Turning off voice for c1 prevents telemetry voice_active=True from re-enabling it
            self.assertFalse(ctrl.toggle_voice("claude-code:c1", currently_active=True))
            self.assertFalse(ctrl.is_voice_enabled("claude-code:c1", telemetry_voice_active=True))
            s1.last_assistant_text = "Otro mensaje de CC que no debe sonar"
            ctrl.sync_voice_sessions([s1, s2])
            self.assertEqual(m_speak.call_count, 2)

    def test_tts_defaults_to_salome_and_plus_25_speed_and_wal_parallel_guard(self):
        import os
        import tempfile
        from unittest import mock
        from dass_aos.tui.controller import (
            DEFAULT_TTS_RATE,
            DEFAULT_TTS_VOICE,
            SessionController,
            TTSManager,
            normalize_tts_rate,
            normalize_tts_voice,
        )

        self.assertEqual(DEFAULT_TTS_VOICE, "es-CO-SalomeNeural")
        self.assertEqual(DEFAULT_TTS_RATE, "+25%")
        self.assertEqual(normalize_tts_voice("Salome"), "es-CO-SalomeNeural")
        self.assertEqual(normalize_tts_voice("salomé"), "es-CO-SalomeNeural")
        self.assertEqual(normalize_tts_rate("0.25+"), "+25%")
        self.assertEqual(normalize_tts_rate("+0.25"), "+25%")
        self.assertEqual(normalize_tts_rate("+25%"), "+25%")

        with mock.patch.dict("os.environ", {}, clear=False):
            os.environ.pop("AOS_TTS_VOICE", None)
            os.environ.pop("AOS_TTS_RATE", None)
            tts = TTSManager()
            self.assertEqual(tts.voice, "es-CO-SalomeNeural")
            self.assertEqual(tts.rate, "+25%")
            cmd, env = tts._build_tts_command("Hola prueba", voice=tts.voice, rate=tts.rate)
            self.assertTrue(cmd)
            self.assertEqual(env["AOS_TTS_VOICE"], "es-CO-SalomeNeural")
            self.assertEqual(env["AOS_TTS_RATE"], "+25%")
            self.assertEqual(env["AOS_TTS_SAPI_RATE"], "2")

        # Parallel IDE WAL guard detects open Antigravity 2.0 session
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ide_convs = root / "antigravity" / "conversations"
            cli_home = root / "antigravity-cli"
            ide_convs.mkdir(parents=True)
            cli_home.mkdir(parents=True)
            ctrl = SessionController(project_root=root, antigravity_cli_home=cli_home)
            self.assertFalse(ctrl.is_agy_ide_session_open_in_ide("sess-open"))
            (ide_convs / "sess-open.db-wal").write_bytes(b"wal")
            self.assertTrue(ctrl.is_agy_ide_session_open_in_ide("sess-open"))

    @unittest.skipUnless(TEXTUAL_AVAILABLE, "optional `[tui]` dependency (textual) not installed")
    def test_workflow_blueprint_cards_task_inspector_and_center_canvas_views(self):
        from textual.widgets import RichLog

        from dass_aos.telemetry import (
            AgentSessionInfo,
            AgentTaskInfo,
            WorkflowAgentNode,
            WorkflowPhaseInfo,
        )
        from dass_aos.tui.app import AosTuiApp
        from dass_aos.tui.widgets import (
            format_subagent_graph,
            format_task_detail_lines,
            format_task_row_cells,
        )

        wf_done = AgentTaskInfo(
            id="wf_e160d334",
            agent="claude-code",
            status="finished",
            title="Workflow: matriz-v2-roles-puntuales",
            session_id="sess-wf-ui",
            started_at=1795715793.0,
            updated_at=1795717429.0,
            kind="workflow",
            summary="Rehace la matriz de perfiles (003 F4) con verificación",
            total_tokens=1946512,
            tool_calls=272,
            model="claude-opus-5-5",
            logs=["HU: 8/8 módulos; 25 codes partidos"],
            phases=[
                WorkflowPhaseInfo(
                    index=1,
                    title="HU",
                    detail="un agente por módulo",
                    status="done",
                    agents=[
                        WorkflowAgentNode(
                            agent_id="a1",
                            label="HU:CONT",
                            phase_title="HU",
                            phase_index=1,
                            state="done",
                            duration_seconds=220.0,
                            tokens=142000,
                            tool_calls=19,
                            summary="CONT: 7 roles, 29 filas",
                        ),
                        WorkflowAgentNode(
                            agent_id="a2",
                            label="HU:FACT",
                            phase_title="HU",
                            phase_index=1,
                            state="done",
                            duration_seconds=195.0,
                            tokens=130000,
                            tool_calls=16,
                            summary="FACT: 22 filas cambiadas",
                        ),
                    ],
                ),
                WorkflowPhaseInfo(
                    index=2,
                    title="Critico",
                    detail="chequeo mecánico",
                    status="done",
                    agents=[
                        WorkflowAgentNode(
                            agent_id="a3",
                            label="matriz:critico-v2",
                            phase_title="Critico",
                            phase_index=2,
                            state="done",
                            duration_seconds=85.0,
                            tokens=98000,
                            tool_calls=11,
                            summary="Chequeo 0 errores",
                        ),
                    ],
                ),
            ],
        )
        wf_done.subagents = [ag for ph in wf_done.phases for ag in ph.agents]

        wf_err = AgentTaskInfo(
            id="wf_bb34cabe",
            agent="claude-code",
            status="failed",
            title="Workflow: matriz-v2-aplicar-respuestas",
            session_id="sess-wf-ui",
            started_at=1795723049.0,
            updated_at=1795723110.0,
            kind="workflow",
            summary="Aplica 117 respuestas del usuario",
            total_tokens=107950,
            tool_calls=6,
            error="You've hit your 5-hour limit · resets 5:40pm",
            phases=[
                WorkflowPhaseInfo(
                    index=1,
                    title="Aplicar",
                    status="failed",
                    agents=[
                        WorkflowAgentNode(
                            agent_id="ae1",
                            label="aplicar",
                            phase_title="Aplicar",
                            state="error",
                            summary="You've hit your 5-hour limit",
                        )
                    ],
                )
            ],
        )
        wf_err.subagents = [ag for ph in wf_err.phases for ag in ph.agents]

        sess = AgentSessionInfo(
            tool="claude-code",
            session_id="sess-wf-ui",
            title="Orden de fases 004 y 003",
            status="idle",
            workflows=["Workflow: matriz-v2-roles-puntuales", "Workflow: matriz-v2-aplicar-respuestas", "Skill: artifact-capabilities"],
            tasks=[wf_err, wf_done],
        )

        # 1) Compact sidebar graph: shows workflow names, phase bars, agent counts, errors, and NO `[WF] workflow` or `✓ finishe`
        compact_plain = format_subagent_graph(sess, [sess], [wf_err, wf_done], expanded=False, width=32).plain
        self.assertIn("WORKFLOWS (2)", compact_plain)
        self.assertIn("matriz-v2-roles", compact_plain)
        self.assertIn("2/2", compact_plain)
        self.assertIn("5-hour limit", compact_plain)
        self.assertNotIn("finishe\n", compact_plain)
        self.assertNotIn("[WF] workflow", compact_plain)

        # 2) Expanded Blueprint graph: shows pipeline ribbon, phases, parallel agents, tokens, tools, and logs
        blueprint_plain = format_subagent_graph(sess, [sess], [wf_err, wf_done], expanded=True, width=92).plain
        self.assertIn("HU:CONT", blueprint_plain)
        self.assertIn("HU:FACT", blueprint_plain)
        self.assertIn("matriz:critico-v2", blueprint_plain)
        self.assertIn("1.95M", blueprint_plain)
        self.assertIn("272 tools", blueprint_plain)
        self.assertIn("25 codes partidos", blueprint_plain)

        # 3) Task row cells & structured Task Inspector lines
        title_cell, status_cell, time_cell = format_task_row_cells(wf_done)
        self.assertIn("◈", title_cell.plain)
        self.assertNotIn("Workflow:", title_cell.plain)
        self.assertIn("matriz-v2-roles", title_cell.plain)
        self.assertEqual(status_cell.plain, "✓")
        self.assertNotIn("(", time_cell.plain)

        detail_plain = "\n".join(ln.plain for ln in format_task_detail_lines(wf_done, width=70))
        self.assertIn("matriz-v2-roles-puntuales", detail_plain)
        self.assertIn("HU:CONT", detail_plain)
        self.assertIn("CONT: 7 roles, 29 filas", detail_plain)

        # 4) Interactive TUI center canvas switches cleanly on `g` and `log` while preserving PTY height in `terminal`
        tmp_dir = Path(tempfile.mkdtemp())
        try:
            proj = tmp_dir / "repo"
            proj.mkdir()
            init_project(proj, project_name="wf-ui-demo", tools=["claude-code"])

            async def _run_ui():
                app = AosTuiApp(
                    proj,
                    interval=60.0,
                    claude_home=tmp_dir / "cc",
                    antigravity_home=tmp_dir / "ag",
                )
                async with app.run_test(size=(136, 40)) as pilot:
                    await pilot.pause(0.45)
                    for _ in range(30):
                        if app.snapshot is not None and not app._refreshing:
                            break
                        await pilot.pause(0.1)
                    app._paused = True
                    app._apply_snapshot(app.snapshot)
                    app.snapshot.sessions = [sess]
                    app.snapshot.tasks = [wf_err, wf_done]
                    app._dirty_tabs.add("tab-agents")
                    await pilot.press("3")
                    await pilot.pause(0.2)

                    # Disconnected terminal preview already embeds workflow blueprint
                    from dass_aos.tui.pty_terminal import AgentTerminalWidget
                    term = app.query_one("#agent-terminal-pane", AgentTerminalWidget)
                    self.assertTrue(term.display)
                    self.assertGreaterEqual(term.size.height, 12)

                    # Pressing `g` reveals `#agent-center-canvas` with full Blueprint
                    await pilot.press("g")
                    await pilot.pause(0.15)
                    canvas = app.query_one("#agent-center-canvas", RichLog)
                    self.assertTrue(canvas.display)
                    canvas_text = "\n".join(ln.text for ln in canvas.lines)
                    self.assertIn("HU:CONT", canvas_text)

                    # Switching back to `terminal` restores terminal widget AND preserves the idle workflow Blueprint across refresh_viewport
                    await pilot.press("g")
                    await pilot.pause(0.1)
                    self.assertTrue(term.display)
                    self.assertFalse(canvas.display)
                    self.assertIsNotNone(getattr(term, "_idle_preview", None))
                    self.assertIn("HU:CONT", term._idle_preview.plain)

                    # Grafo mode in the center + `z` opens ZoomScreen on Workflows & Subagentes (never launches PTY)
                    await pilot.press("g")
                    await pilot.pause(0.1)
                    canvas.focus()
                    await pilot.pause(0.05)
                    await pilot.press("z")
                    await pilot.pause(0.15)
                    self.assertEqual(app.screen.__class__.__name__, "ZoomScreen")
                    self.assertIsNone(app.screen._pty_session)
                    await pilot.press("escape")
                    await pilot.pause(0.1)

            asyncio.run(_run_ui())
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()



