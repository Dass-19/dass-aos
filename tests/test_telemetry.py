"""Tests for `dass_aos.telemetry` and `aos tui` dependency handling (std-lib only)."""
from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from dass_aos.bootstrap import init_project
from dass_aos.cli import main as cli_main


class TestTelemetry(unittest.TestCase):
    def setUp(self):
        self.temp_dir = Path(tempfile.mkdtemp())
        self.project_root = self.temp_dir / "repo"
        self.project_root.mkdir()
        init_project(self.project_root, project_name="demo-tui", tools=["claude-code", "antigravity"])
        # Keep active plans clean per test
        for p in (self.project_root / ".aos" / "plans" / "active").glob("*.md"):
            p.unlink()

        self.claude_home = self.temp_dir / "claude_home"
        self.agy_home = self.temp_dir / "agy_home"
        self.claude_home.mkdir()
        self.agy_home.mkdir()

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_collect_telemetry_reads_aos_plans_specs_gotchas_and_lessons(self):
        from dass_aos.telemetry import collect_telemetry

        plan_file = self.project_root / ".aos" / "plans" / "active" / "001-demo.md"
        plan_file.write_text(
            "---\nid: 1\nstatus: active\n---\n\n"
            "# Plan: Feature — Demo TUI\n\n"
            "- [x] Fase 1: Discovery\n  - Nota subitem\n"
            "- [ ] Fase 2: Implementación\n"
            "- [ ] Fase 3: Verificación\n\n"
            "## Registro de Preguntas y Decisiones (Discovery Trail)\n"
            "- **Pregunta:** ¿Color azul?\n"
            "- **Decisión:**\n",
            encoding="utf-8",
        )
        gotcha_file = self.project_root / ".aos" / "knowledge" / "gotchas" / "cp1252-bug.md"
        gotcha_file.write_text(
            "---\ntitle: Windows cp1252 bug\nseverity: high\nstatus: abierta\n---\n\n# Windows cp1252 bug\n",
            encoding="utf-8",
        )
        ledger = self.project_root / ".aos" / "knowledge" / "lessons" / "LEDGER.md"
        ledger.write_text(
            "| Fecha | Artefacto | Evidencia | Efecto |\n"
            "|---|---|---|---|\n"
            "| 2026-11-16 | `telemetry.py` | test_x | Separación limpia |\n",
            encoding="utf-8",
        )

        snap = collect_telemetry(
            self.project_root,
            claude_home=self.claude_home,
            antigravity_home=self.agy_home,
        )

        self.assertEqual(snap.status_report.state, "Needs decision")
        self.assertEqual(len(snap.active_plans), 1)
        plan = snap.active_plans[0]
        self.assertEqual(plan.done, 1)
        self.assertEqual(plan.total, 3)
        self.assertEqual(plan.unanswered_questions, 1)
        self.assertEqual(len(plan.phases), 3)
        self.assertTrue(plan.phases[0].done)
        self.assertEqual(plan.phases[0].details, ["Nota subitem"])
        self.assertTrue(any(g["title"] == "Windows cp1252 bug" and g["severity"] == "high" for g in snap.gotchas))
        self.assertTrue(any("telemetry.py" in lesson for lesson in snap.lessons))

    def test_collect_telemetry_parses_claude_sessions_tasks_and_tolerates_corrupt_jsonl(self):
        from dass_aos.telemetry import collect_telemetry

        sessions_dir = self.claude_home / "sessions"
        sessions_dir.mkdir(parents=True)
        (sessions_dir / "100.json").write_text(
            json.dumps({
                "pid": 100,
                "sessionId": "sess-match",
                "cwd": str(self.project_root),
                "status": "busy",
                "name": "build-tui",
                "entrypoint": "cli",
                "updatedAt": 1700000000000,
            }),
            encoding="utf-8",
        )
        # Other project session must be filtered out
        (sessions_dir / "200.json").write_text(
            json.dumps({
                "pid": 200,
                "sessionId": "sess-other",
                "cwd": str(self.temp_dir / "other-repo"),
                "status": "idle",
            }),
            encoding="utf-8",
        )

        # Encoded project directory (Claude Code maps every non-alphanumeric char to "-")
        from dass_aos.telemetry import _encode_claude_cwd

        proj_dir = self.claude_home / "projects" / _encode_claude_cwd(self.project_root)
        proj_dir.mkdir(parents=True)
        jsonl_path = proj_dir / "sess-match.jsonl"
        jsonl_path.write_text(
            "\n".join([
                json.dumps({"type": "ai-title", "aiTitle": "Implementar TUI", "sessionId": "sess-match"}),
                json.dumps({
                    "type": "assistant",
                    "timestamp": "2026-11-16T10:00:00Z",
                    "message": {
                        "content": [
                            {"type": "tool_use", "name": "Edit", "input": {"file_path": "dass_aos/cli.py"}},
                            {"type": "tool_use", "name": "Agent", "input": {"description": "Explorer"}},
                        ]
                    },
                }),
                json.dumps({
                    "type": "cost-state",
                    "sessionId": "sess-match",
                    "totalCostUSD": 0.12,
                    "totalLinesAdded": 42,
                }),
                "{corrupt partial line being written",
            ]) + "\n",
            encoding="utf-8",
        )

        tasks_dir = self.claude_home / "tasks" / "sess-match"
        tasks_dir.mkdir(parents=True)
        (tasks_dir / "1.json").write_text(
            json.dumps({"id": "1", "subject": "Run unit tests", "status": "in_progress"}),
            encoding="utf-8",
        )

        snap = collect_telemetry(
            self.project_root,
            claude_home=self.claude_home,
            antigravity_home=self.agy_home,
        )

        claude_sessions = [s for s in snap.sessions if s.tool == "claude-code"]
        self.assertEqual(len(claude_sessions), 1)
        sess = claude_sessions[0]
        self.assertEqual(sess.session_id, "sess-match")
        self.assertEqual(sess.title, "Implementar TUI")
        self.assertEqual(sess.status, "busy")
        self.assertIn("Edit", sess.recent_tools)
        self.assertIn("Explorer", sess.subagents)
        self.assertEqual(len(sess.tasks), 1)
        self.assertEqual(sess.tasks[0].status, "in_progress")

    def test_collect_telemetry_handles_iso_or_invalid_claude_updated_at(self):
        from dass_aos.telemetry import collect_telemetry

        sessions_dir = self.claude_home / "sessions"
        sessions_dir.mkdir(parents=True)
        (sessions_dir / "101.json").write_text(
            json.dumps({
                "pid": 101,
                "sessionId": "sess-iso",
                "cwd": str(self.project_root),
                "status": "idle",
                "updatedAt": "2026-11-16T10:30:00Z",
            }),
            encoding="utf-8",
        )
        snap = collect_telemetry(self.project_root, claude_home=self.claude_home, antigravity_home=self.agy_home)
        self.assertEqual(len(snap.sessions), 1)
        self.assertEqual(snap.sessions[0].session_id, "sess-iso")
        self.assertGreater(snap.sessions[0].updated_at, 0.0)

    def test_collect_telemetry_parses_antigravity_transcript_and_background_tasks(self):
        from dass_aos.telemetry import collect_telemetry

        conv_id = "conv-1234"
        seen_file = self.project_root / ".aos" / "native" / "antigravity-seen.txt"
        seen_file.parent.mkdir(parents=True, exist_ok=True)
        seen_file.write_text(f"{conv_id}\n", encoding="utf-8")

        brain_dir = self.agy_home / "brain" / conv_id / ".system_generated"
        (brain_dir / "logs").mkdir(parents=True)
        (brain_dir / "tasks").mkdir(parents=True)

        (brain_dir / "logs" / "transcript.jsonl").write_text(
            "\n".join([
                json.dumps({
                    "step_index": 0,
                    "source": "USER_EXPLICIT",
                    "type": "USER_INPUT",
                    "status": "DONE",
                    "created_at": "2026-11-16T10:35:00Z",
                    "content": "Haz la TUI",
                }),
                json.dumps({
                    "step_index": 1,
                    "source": "MODEL",
                    "type": "PLANNER_RESPONSE",
                    "status": "DONE",
                    "created_at": "2026-11-16T10:36:00Z",
                    "tool_calls": [
                        {"name": "read_file", "arguments": {"Path": str(self.project_root / "dass_aos" / "cli.py")}},
                        {"name": "invoke_subagent", "arguments": {"Role": "UI Designer", "TypeName": "self"}},
                    ],
                }),
                "{truncated-json",
            ]) + "\n",
            encoding="utf-8",
        )
        (brain_dir / "tasks" / "task-14.log").write_text(
            "line 1\nline 2\nAll checks passed!\n",
            encoding="utf-8",
        )

        # Unrelated Antigravity conversation should be ignored
        other_logs = self.agy_home / "brain" / "other-conv" / ".system_generated" / "logs"
        other_logs.mkdir(parents=True)
        (other_logs / "transcript.jsonl").write_text(
            json.dumps({"step_index": 0, "content": "working on /tmp/unrelated"}) + "\n",
            encoding="utf-8",
        )

        snap = collect_telemetry(
            self.project_root,
            claude_home=self.claude_home,
            antigravity_home=self.agy_home,
        )

        agy_sessions = [s for s in snap.sessions if s.tool == "antigravity"]
        self.assertEqual(len(agy_sessions), 1)
        sess = agy_sessions[0]
        self.assertEqual(sess.session_id, conv_id)
        self.assertIn("read_file", sess.recent_tools)
        self.assertTrue(any("UI Designer" in sub for sub in sess.subagents))
        self.assertEqual(len(sess.tasks), 1)
        self.assertEqual(sess.tasks[0].id, "task-14")
        self.assertIn("All checks passed!", sess.tasks[0].tail_lines[-1])

    def test_collect_telemetry_reads_git_changes_and_diff_snapshots(self):
        from dass_aos.telemetry import collect_telemetry, diff_snapshots

        subprocess.run(["git", "init"], cwd=str(self.project_root), check=True, capture_output=True)
        subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=str(self.project_root), check=True)
        subprocess.run(["git", "config", "user.name", "Test"], cwd=str(self.project_root), check=True)
        readme = self.project_root / "README.md"
        readme.write_text("v1\n", encoding="utf-8")
        subprocess.run(["git", "add", "README.md"], cwd=str(self.project_root), check=True)
        subprocess.run(["git", "commit", "-m", "init"], cwd=str(self.project_root), check=True, capture_output=True)

        plan_file = self.project_root / ".aos" / "plans" / "active" / "001-demo.md"
        plan_file.write_text("# Plan\n\n- [ ] Fase 1: A\n- [ ] Fase 2: B\n", encoding="utf-8")

        prev = collect_telemetry(self.project_root, claude_home=self.claude_home, antigravity_home=self.agy_home)
        self.assertTrue(prev.git.available)

        # Simulate agent progress: complete phase 1 and modify README.md
        plan_file.write_text("# Plan\n\n- [x] Fase 1: A\n- [ ] Fase 2: B\n", encoding="utf-8")
        readme.write_text("v2\n", encoding="utf-8")

        curr = collect_telemetry(self.project_root, claude_home=self.claude_home, antigravity_home=self.agy_home)
        self.assertFalse(curr.git.clean)
        self.assertTrue(any(c.path == "README.md" for c in curr.git.changes))

        events = diff_snapshots(prev, curr)
        messages = " | ".join(e.message for e in events)
        self.assertIn("1/2", messages)
        self.assertIn("README.md", messages)

    def test_cli_tui_reports_missing_optional_dependency_gracefully(self):
        import io
        from contextlib import redirect_stderr

        buf = io.StringIO()
        with mock.patch("dass_aos.tui._import_textual", side_effect=ImportError("No module named 'textual'")):
            with redirect_stderr(buf):
                code = cli_main(["tui", "--project-root", str(self.project_root)])
        self.assertNotEqual(code, 0)
        self.assertIn("dass-aos[tui]", buf.getvalue())

    def test_collect_telemetry_fast_tick_reuses_slow_checks_and_updates_plan(self):
        from dass_aos.telemetry import collect_telemetry

        plan_file = self.project_root / ".aos" / "plans" / "active" / "001-demo.md"
        plan_file.write_text("# Plan\n\n- [ ] Fase 1: A\n- [ ] Fase 2: B\n", encoding="utf-8")

        first = collect_telemetry(
            self.project_root,
            claude_home=self.claude_home,
            antigravity_home=self.agy_home,
            include_slow=True,
        )
        plan_file.write_text("# Plan\n\n- [x] Fase 1: A\n- [ ] Fase 2: B\n", encoding="utf-8")

        with mock.patch("dass_aos.telemetry.collect_findings", side_effect=AssertionError("should not rerun doctor")):
            second = collect_telemetry(
                self.project_root,
                claude_home=self.claude_home,
                antigravity_home=self.agy_home,
                prev_snapshot=first,
                include_slow=False,
            )

        self.assertEqual(second.active_plans[0].done, 1)
        self.assertEqual(second.doctor_findings, first.doctor_findings)

    def test_collect_telemetry_aggregates_tokens_without_double_counting_claude_and_agy(self):
        from dass_aos.telemetry import collect_telemetry

        # 1. Claude session with duplicate requestId streaming lines
        from dass_aos.telemetry import _encode_claude_cwd

        proj_dir = self.claude_home / "projects" / _encode_claude_cwd(self.project_root)
        proj_dir.mkdir(parents=True)
        claude_jsonl = proj_dir / "sess-tok.jsonl"
        claude_jsonl.write_text(
            "\n".join([
                json.dumps({
                    "type": "assistant",
                    "requestId": "req-1",
                    "timestamp": "2026-11-16T12:00:00Z",
                    "message": {
                        "usage": {
                            "input_tokens": 100,
                            "cache_creation_input_tokens": 500,
                            "cache_read_input_tokens": 2000,
                            "output_tokens": 300,
                            "output_tokens_details": {"thinking_tokens": 80},
                        },
                        "content": [{"type": "tool_use", "name": "Read", "input": {"file_path": "a.py"}}],
                    },
                }),
                json.dumps({
                    "type": "assistant",
                    "requestId": "req-1",
                    "timestamp": "2026-11-16T12:00:01Z",
                    "message": {
                        "usage": {
                            "input_tokens": 100,
                            "cache_creation_input_tokens": 500,
                            "cache_read_input_tokens": 2000,
                            "output_tokens": 300,
                            "output_tokens_details": {"thinking_tokens": 80},
                        },
                        "content": [{"type": "tool_use", "name": "Grep", "input": {"pattern": "foo"}}],
                    },
                }),
                json.dumps({
                    "type": "cost-state",
                    "sessionId": "sess-tok",
                    "totalCostUSD": 0.45,
                }),
            ]) + "\n",
            encoding="utf-8",
        )

        # 2. Antigravity session with two turns
        conv_id = "conv-tok"
        seen_file = self.project_root / ".aos" / "native" / "antigravity-seen.txt"
        seen_file.parent.mkdir(parents=True, exist_ok=True)
        seen_file.write_text(f"{conv_id}\n", encoding="utf-8")
        agy_logs = self.agy_home / "brain" / conv_id / ".system_generated" / "logs"
        agy_logs.mkdir(parents=True)
        agy_jsonl = agy_logs / "transcript.jsonl"
        agy_jsonl.write_text(
            "\n".join([
                json.dumps({
                    "step_index": 1,
                    "type": "PLANNER_RESPONSE",
                    "status": "DONE",
                    "created_at": "2026-11-16T12:01:00Z",
                    "input_tokens": 1000,
                    "cache_read_tokens": 0,
                    "output_tokens": 200,
                    "tool_calls": [{"name": "run_command", "arguments": {"CommandLine": "pytest"}}],
                }),
                json.dumps({
                    "step_index": 2,
                    "type": "PLANNER_RESPONSE",
                    "status": "DONE",
                    "created_at": "2026-11-16T12:02:00Z",
                    "input_tokens": 400,
                    "cache_read_tokens": 1200,
                    "output_tokens": 100,
                    "tool_calls": [{"name": "edit_file", "arguments": {"Path": "x.py"}}],
                }),
            ]) + "\n",
            encoding="utf-8",
        )

        snap = collect_telemetry(self.project_root, claude_home=self.claude_home, antigravity_home=self.agy_home)
        tok = snap.tokens
        # Claude (req-1 counted ONCE!): input_new = 600, cache_read = 2000, out = 300, thinking = 80
        # Agy (2 steps): input_new = 1400, cache_read = 1200, out = 300
        self.assertEqual(tok.input_tokens, 2000)
        self.assertEqual(tok.cache_read_tokens, 3200)
        self.assertEqual(tok.output_tokens, 600)
        self.assertEqual(tok.thinking_tokens, 80)
        by_sess = {s.tool: s for s in tok.by_session}
        self.assertAlmostEqual(by_sess["claude-code"].cost_usd, 0.45, places=2)
        self.assertFalse(by_sess["claude-code"].cost_estimated)
        self.assertGreater(by_sess["antigravity"].cost_usd, 0.0)
        self.assertTrue(by_sess["antigravity"].cost_estimated)
        self.assertTrue(tok.cost_estimated)
        self.assertAlmostEqual(tok.total_cost_usd, 0.45 + by_sess["antigravity"].cost_usd, places=4)

        by_tool = {item.name: item for item in tok.by_tool}
        self.assertIn("run_command", by_tool)
        self.assertEqual(by_tool["run_command"].input_tokens, 1000)
        self.assertEqual(by_tool["run_command"].output_tokens, 200)
        # req-1 had Read + Grep: 600 input + 300 output split cleanly without double counting
        self.assertEqual(by_tool["Read"].input_tokens + by_tool["Grep"].input_tokens, 600)
        self.assertGreater(len(tok.by_category), 0)
        self.assertGreater(len(tok.harness_weights), 0)

        # Incremental append on Antigravity transcript adds only the new turn
        with agy_jsonl.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({
                "step_index": 3,
                "type": "PLANNER_RESPONSE",
                "status": "DONE",
                "created_at": "2026-11-16T12:03:00Z",
                "input_tokens": 300,
                "cache_read_tokens": 1600,
                "output_tokens": 50,
                "tool_calls": [{"name": "run_command", "arguments": {"CommandLine": "ruff"}}],
            }) + "\n")

        snap2 = collect_telemetry(self.project_root, claude_home=self.claude_home, antigravity_home=self.agy_home)
        self.assertEqual(snap2.tokens.input_tokens, 2300)
        self.assertEqual(snap2.tokens.output_tokens, 650)

    def test_tokens_are_scoped_to_this_project_workspace(self):
        import os
        import sqlite3
        import time

        from dass_aos.telemetry import _encode_claude_cwd, collect_telemetry

        def claude_turn(msg_id, req_id, inp, out):
            return json.dumps({"type": "assistant", "requestId": req_id, "message": {
                "id": msg_id, "usage": {"input_tokens": inp, "output_tokens": out}, "content": []}})

        # Claude: two sessions + one subagent transcript; session B replays A's call (resume).
        proj_dir = self.claude_home / "projects" / _encode_claude_cwd(self.project_root)
        (proj_dir / "sess-b" / "subagents").mkdir(parents=True)
        (proj_dir / "sess-a.jsonl").write_text(claude_turn("m1", "r1", 100, 10) + "\n", encoding="utf-8")
        (proj_dir / "sess-b.jsonl").write_text(
            claude_turn("m1", "r1", 100, 10) + "\n" + claude_turn("m2", "r2", 50, 5) + "\n", encoding="utf-8")
        (proj_dir / "sess-b" / "subagents" / "agent-x.jsonl").write_text(
            claude_turn("m3", "r3", 7, 1) + "\n", encoding="utf-8")
        old = time.time() - 100
        os.utime(proj_dir / "sess-a.jsonl", (old, old))
        # Another project's Claude transcripts must be ignored.
        other = self.claude_home / "projects" / "c--elsewhere"
        other.mkdir(parents=True)
        (other / "x.jsonl").write_text(claude_turn("m9", "r9", 9999, 9999) + "\n", encoding="utf-8")

        # Antigravity: workspace comes from its own index, not from mentions of the path.
        def agy_conv(conv_id, text):
            logs = self.agy_home / "brain" / conv_id / ".system_generated" / "logs"
            logs.mkdir(parents=True)
            (logs / "transcript.jsonl").write_text(json.dumps(
                {"step_index": 0, "type": "PLANNER_RESPONSE", "content": text,
                 "input_tokens": 1000, "output_tokens": 100}) + "\n", encoding="utf-8")

        agy_conv("mine", "hola")
        agy_conv("mentions-me", f"leyendo {self.project_root.resolve()}")  # other workspace
        root_uri = self.project_root.resolve().as_uri().replace(":", "%3A", 2).replace("%3A", ":", 1)
        con = sqlite3.connect(str(self.agy_home / "conversation_summaries.db"))
        con.execute("CREATE TABLE conversation_summaries (conversation_id text, workspace_uris text)")
        con.executemany("INSERT INTO conversation_summaries VALUES (?, ?)", [
            ("mine", json.dumps([root_uri])),
            ("mentions-me", json.dumps(["file:///c%3A/otro/proyecto"])),
        ])
        con.commit()
        con.close()

        tok = collect_telemetry(self.project_root, claude_home=self.claude_home, antigravity_home=self.agy_home).tokens
        by_id = {s.session_id: s for s in tok.by_session}
        self.assertEqual(set(by_id), {"sess-a", "sess-b", "mine"})
        self.assertEqual(by_id["sess-a"].input_tokens, 100)  # owns the replayed call
        self.assertEqual(by_id["sess-b"].input_tokens, 57)  # r2 + subagent r3, not r1 again
        self.assertEqual(tok.input_tokens, 100 + 57 + 1000)
        self.assertEqual(tok.output_tokens, 10 + 6 + 100)

    def test_incremental_cache_skips_unchanged_plans_sessions_and_tasks(self):
        from dass_aos.telemetry import _encode_claude_cwd, collect_telemetry

        plan_file = self.project_root / ".aos" / "plans" / "active" / "001-cache.md"
        plan_file.write_text("# Plan Cache\n\n- [ ] Fase 1: Cache\n", encoding="utf-8")

        proj_dir = self.claude_home / "projects" / _encode_claude_cwd(self.project_root)
        proj_dir.mkdir(parents=True)
        jpath = proj_dir / "sess-cache.jsonl"
        jpath.write_text(
            json.dumps({"type": "ai-title", "aiTitle": "Cached Session", "sessionId": "sess-cache"}) + "\n",
            encoding="utf-8",
        )

        snap1 = collect_telemetry(self.project_root, claude_home=self.claude_home, antigravity_home=self.agy_home)
        self.assertEqual(snap1.active_plans[0].title, "Plan Cache")

        # Second call with identical mtime_ns and size must reuse cached plan & session parse without reading tail lines
        with mock.patch("dass_aos.telemetry._read_tail_lines", side_effect=AssertionError("should use stat cache")):
            snap2 = collect_telemetry(
                self.project_root,
                claude_home=self.claude_home,
                antigravity_home=self.agy_home,
                prev_snapshot=snap1,
                include_slow=False,
            )
        self.assertEqual(snap2.active_plans[0].title, "Plan Cache")
        self.assertEqual(snap2.sessions[0].title, "Cached Session")

        # Updating only subagent .meta.json (finished: False -> True) while .jsonl is unchanged must invalidate cache
        sub_dir = proj_dir / "sess-cache" / "subagents"
        sub_dir.mkdir(parents=True)
        meta_p = sub_dir / "agent-sub1.meta.json"
        jsonl_p = sub_dir / "agent-sub1.jsonl"
        meta_p.write_text(json.dumps({"agentType": "reviewer", "description": "Check", "finished": False}), encoding="utf-8")
        jsonl_p.write_text(json.dumps({"type": "user", "timestamp": "2026-11-18T10:00:00Z"}) + "\n", encoding="utf-8")

        snap3 = collect_telemetry(self.project_root, claude_home=self.claude_home, antigravity_home=self.agy_home)
        self.assertEqual(snap3.tasks[0].status, "running")

        meta_p.write_text(json.dumps({"agentType": "reviewer", "description": "Check", "finished": True}), encoding="utf-8")
        snap4 = collect_telemetry(self.project_root, claude_home=self.claude_home, antigravity_home=self.agy_home)
        self.assertEqual(snap4.tasks[0].status, "finished")

    def test_maps_workflows_subagents_tasks_datetimes_and_touched_files_for_both_agents(self):
        from dass_aos.telemetry import _encode_claude_cwd, collect_telemetry

        # 1. Claude Code session with subagents (.meta.json + .jsonl), tool-results, Workflow, Skill, teams, file-history-delta
        proj_dir = self.claude_home / "projects" / _encode_claude_cwd(self.project_root)
        sub_dir = proj_dir / "sess-wf" / "subagents"
        tr_dir = proj_dir / "sess-wf" / "tool-results"
        sub_dir.mkdir(parents=True)
        tr_dir.mkdir(parents=True)

        (sub_dir / "agent-a111.meta.json").write_text(
            json.dumps({
                "agentType": "reviewer",
                "description": "Lens review: security",
                "toolUseId": "toolu_sub1",
                "spawnDepth": 1,
                "requestShape": "background",
                "finished": False,
            }),
            encoding="utf-8",
        )
        (sub_dir / "agent-a111.jsonl").write_text(
            "\n".join([
                json.dumps({"type": "user", "timestamp": "2026-11-18T10:00:00Z", "message": {"content": "Audit"}}),
                json.dumps({
                    "type": "assistant",
                    "timestamp": "2026-11-18T10:02:30Z",
                    "message": {"content": [{"type": "text", "text": "Revisando permisos..."}]},
                }),
            ]) + "\n",
            encoding="utf-8",
        )
        (tr_dir / "b999.txt").write_text("pytest output line 1\n5 passed\n", encoding="utf-8")

        team_dir = self.claude_home / "teams" / "session-sess-wf"
        team_dir.mkdir(parents=True)
        (team_dir / "config.json").write_text(
            json.dumps({
                "name": "session-sess-wf",
                "leadSessionId": "sess-wf",
                "members": [
                    {"name": "team-lead", "agentType": "team-lead"},
                    {"name": "qa-worker", "agentType": "qa-tester"},
                ],
            }),
            encoding="utf-8",
        )

        (proj_dir / "sess-wf.jsonl").write_text(
            "\n".join([
                json.dumps({"type": "ai-title", "aiTitle": "Workflow Session", "sessionId": "sess-wf"}),
                json.dumps({
                    "type": "file-history-delta",
                    "trackingPath": str(self.project_root / "dass_aos" / "telemetry.py"),
                    "timestamp": "2026-11-18T10:01:00Z",
                }),
                json.dumps({
                    "type": "assistant",
                    "timestamp": "2026-11-18T10:01:10Z",
                    "message": {
                        "stop_reason": "tool_use",
                        "content": [
                            {
                                "type": "tool_use",
                                "id": "tu-wf",
                                "name": "Workflow",
                                "input": {"scriptPath": str(self.project_root / ".claude" / "workflows" / "coordinar.js")},
                            },
                            {
                                "type": "tool_use",
                                "id": "tu-sk",
                                "name": "Skill",
                                "input": {"skill": "phased-delivery", "args": "Fase 2"},
                            },
                            {
                                "type": "tool_use",
                                "id": "tu-bg",
                                "name": "Bash",
                                "input": {"command": "python -m unittest", "run_in_background": True},
                            },
                            {
                                "type": "tool_use",
                                "id": "tu-ed",
                                "name": "Edit",
                                "input": {"file_path": str(self.project_root / "dass_aos" / "tui" / "app.py")},
                            },
                        ],
                    },
                }),
                json.dumps({
                    "type": "user",
                    "timestamp": "2026-11-18T10:01:20Z",
                    "message": {
                        "content": [
                            {"type": "tool_result", "tool_use_id": "tu-wf", "content": "ok"},
                            {"type": "tool_result", "tool_use_id": "tu-sk", "content": "ok"},
                            {"type": "tool_result", "tool_use_id": "tu-bg", "content": "ok"},
                            {"type": "tool_result", "tool_use_id": "tu-ed", "content": "ok"},
                        ]
                    },
                }),
            ]) + "\n",
            encoding="utf-8",
        )

        # 2. Antigravity session with run_workflow, invoke_subagent, schedule, edit_file, and background task log
        conv_id = "conv-wf"
        seen_file = self.project_root / ".aos" / "native" / "antigravity-seen.txt"
        seen_file.parent.mkdir(parents=True, exist_ok=True)
        seen_file.write_text(f"{conv_id}\n", encoding="utf-8")
        brain_dir = self.agy_home / "brain" / conv_id / ".system_generated"
        (brain_dir / "logs").mkdir(parents=True)
        (brain_dir / "tasks").mkdir(parents=True)
        (brain_dir / "tasks" / "task-77.log").write_text("Created At: 2026-11-18T10:05:00Z\nDone\n", encoding="utf-8")
        (brain_dir / "logs" / "transcript.jsonl").write_text(
            "\n".join([
                json.dumps({
                    "step_index": 1,
                    "type": "PLANNER_RESPONSE",
                    "status": "DONE",
                    "created_at": "2026-11-18T10:05:10Z",
                    "tool_calls": [
                        {
                            "name": "run_workflow",
                            "arguments": {"ScriptPath": "workflows/audit.py", "Description": "Audit all modules"},
                        },
                        {
                            "name": "invoke_subagent",
                            "arguments": {"Role": "Security Verifier", "TypeName": "research"},
                        },
                        {
                            "name": "write_file",
                            "arguments": {"Path": str(self.project_root / "dass_aos" / "tui" / "controller.py")},
                        },
                    ],
                }),
            ]) + "\n",
            encoding="utf-8",
        )

        snap = collect_telemetry(self.project_root, claude_home=self.claude_home, antigravity_home=self.agy_home)
        by_tool = {s.tool: s for s in snap.sessions}

        cc = by_tool["claude-code"]
        self.assertTrue(any("coordinar.js" in w for w in cc.workflows))
        self.assertTrue(any("phased-delivery" in w for w in cc.workflows))
        self.assertTrue(any("reviewer" in sub or "Lens review: security" in sub for sub in cc.subagents))
        self.assertTrue(any("qa-worker" in sub for sub in cc.subagents))
        self.assertIn("dass_aos/telemetry.py", cc.touched_files)
        self.assertIn("dass_aos/tui/app.py", cc.touched_files)

        sub_tasks = [t for t in cc.tasks if t.id == "agent-a111"]
        self.assertEqual(len(sub_tasks), 1)
        self.assertEqual(sub_tasks[0].kind, "subagent")
        self.assertEqual(sub_tasks[0].status, "running")
        self.assertGreater(sub_tasks[0].started_at, 0.0)
        self.assertGreaterEqual(sub_tasks[0].updated_at, sub_tasks[0].started_at)
        self.assertAlmostEqual(sub_tasks[0].duration_seconds, 150.0, places=0)

        ag = by_tool["antigravity"]
        self.assertTrue(any("audit.py" in w or "Audit all modules" in w for w in ag.workflows))
        self.assertIn("dass_aos/tui/controller.py", ag.touched_files)
        self.assertTrue(any(t.kind == "workflow" for t in ag.tasks))
        self.assertTrue(all(t.started_at > 0 and t.updated_at >= t.started_at for t in ag.tasks))

    def test_detects_pending_status_and_reason_for_claude_and_antigravity_and_emits_event(self):
        from dass_aos.telemetry import _encode_claude_cwd, collect_telemetry, diff_snapshots

        proj_dir = self.claude_home / "projects" / _encode_claude_cwd(self.project_root)
        proj_dir.mkdir(parents=True)
        cc_jsonl = proj_dir / "sess-pend.jsonl"
        cc_jsonl.write_text(
            json.dumps({
                "type": "assistant",
                "timestamp": "2026-11-18T11:00:00Z",
                "message": {
                    "stop_reason": "tool_use",
                    "content": [
                        {
                            "type": "tool_use",
                            "id": "tu-ask",
                            "name": "AskUserQuestion",
                            "input": {
                                "questions": [{"question": "¿Aprobamos la Fase 2?"}],
                            },
                        }
                    ],
                },
            }) + "\n",
            encoding="utf-8",
        )

        conv_id = "conv-pend"
        seen_file = self.project_root / ".aos" / "native" / "antigravity-seen.txt"
        seen_file.parent.mkdir(parents=True, exist_ok=True)
        seen_file.write_text(f"{conv_id}\n", encoding="utf-8")
        agy_logs = self.agy_home / "brain" / conv_id / ".system_generated" / "logs"
        agy_logs.mkdir(parents=True)
        agy_jsonl = agy_logs / "transcript.jsonl"
        agy_jsonl.write_text(
            json.dumps({
                "step_index": 0,
                "type": "USER_INPUT",
                "status": "DONE",
                "created_at": "2026-11-18T11:00:00Z",
                "content": "Hola",
            }) + "\n",
            encoding="utf-8",
        )

        snap1 = collect_telemetry(self.project_root, claude_home=self.claude_home, antigravity_home=self.agy_home)
        cc_sess = next(s for s in snap1.sessions if s.tool == "claude-code")
        self.assertEqual(cc_sess.status, "pending")
        self.assertIn("¿Aprobamos la Fase 2?", cc_sess.pending_reason)

        # Now Antigravity enters pending via ask_question, while Claude receives its tool_result
        with cc_jsonl.open("a", encoding="utf-8") as fh:
            fh.write(
                json.dumps({
                    "type": "user",
                    "timestamp": "2026-11-18T11:01:00Z",
                    "message": {"content": [{"type": "tool_result", "tool_use_id": "tu-ask", "content": "Sí"}]},
                }) + "\n"
            )
        with agy_jsonl.open("a", encoding="utf-8") as fh:
            fh.write(
                json.dumps({
                    "step_index": 1,
                    "type": "PLANNER_RESPONSE",
                    "status": "DONE",
                    "created_at": "2026-11-18T11:01:05Z",
                    "tool_calls": [
                        {
                            "name": "ask_question",
                            "args": {"questions": json.dumps([{"question": "¿Dónde ubicar la terminal?"}])},
                        }
                    ],
                }) + "\n"
            )

        snap2 = collect_telemetry(self.project_root, claude_home=self.claude_home, antigravity_home=self.agy_home)
        cc_sess2 = next(s for s in snap2.sessions if s.tool == "claude-code")
        ag_sess2 = next(s for s in snap2.sessions if s.tool == "antigravity")
        self.assertNotEqual(cc_sess2.status, "pending")
        self.assertEqual(cc_sess2.pending_reason, "")
        self.assertEqual(ag_sess2.status, "pending")
        self.assertIn("¿Dónde ubicar la terminal?", ag_sess2.pending_reason)

        events = diff_snapshots(snap1, snap2)
        self.assertTrue(any(ev.level == "warn" and "¿Dónde ubicar la terminal?" in ev.message for ev in events))

    def test_collect_antigravity_discovers_cli_store_and_summary_metadata(self):
        import sqlite3
        from dass_aos.telemetry import collect_telemetry

        gemini_root = self.temp_dir / ".gemini"
        ide_home = gemini_root / "antigravity"
        cli_home = gemini_root / "antigravity-cli"
        ide_id = "ide-1111-2222"
        cli_id = "cli-3333-4444"

        for store, cid, app_dir, title, prompt in [
            (ide_home, ide_id, "antigravity", "IDE Session Title", "Hola desde IDE"),
            (cli_home, cli_id, "antigravity-cli", "CLI Session Title", "Hola desde agy CLI"),
        ]:
            logs_dir = store / "brain" / cid / ".system_generated" / "logs"
            logs_dir.mkdir(parents=True)
            (store / "conversations").mkdir(parents=True)
            (store / "conversations" / f"{cid}.db").write_bytes(b"SQLite format 3\x00")
            (logs_dir / "transcript.jsonl").write_text(
                json.dumps({"step_index": 0, "type": "USER_INPUT", "status": "DONE", "content": prompt}) + "\n",
                encoding="utf-8",
            )
            db_p = store / "conversation_summaries.db"
            con = sqlite3.connect(str(db_p))
            con.execute(
                "CREATE TABLE conversation_summaries "
                "(conversation_id TEXT, title TEXT, workspace_uris TEXT, app_data_dir TEXT)"
            )
            ws_uri = self.project_root.resolve().as_uri()
            con.execute(
                "INSERT INTO conversation_summaries VALUES (?, ?, ?, ?)",
                (cid, title, json.dumps([ws_uri]), app_dir),
            )
            con.commit()
            con.close()

        snap = collect_telemetry(self.project_root, claude_home=self.claude_home, antigravity_home=ide_home)
        by_id = {s.session_id: s for s in snap.sessions if s.tool == "antigravity"}
        self.assertIn(ide_id, by_id)
        self.assertIn(cli_id, by_id)
        self.assertEqual(by_id[ide_id].summary_title, "IDE Session Title")
        self.assertIn("agy-ide", by_id[ide_id].meta)
        self.assertEqual(by_id[cli_id].summary_title, "CLI Session Title")
        self.assertIn("agy-cli", by_id[cli_id].meta)

    def test_recovers_evicted_ide_session_and_non_empty_cli_forks_without_cross_project_leak(self):
        import sqlite3
        from dass_aos.telemetry import collect_telemetry

        gemini_root = self.temp_dir / "gemini_evicted"
        ide_home = gemini_root / "antigravity"
        cli_home = gemini_root / "antigravity-cli"
        evicted_id = "evicted-ide-1111"
        other_proj_id = "other-proj-2222"
        cli_fork_id = "cli-fork-3333"
        empty_stub_id = "cli-empty-4444"

        # 1. Evicted IDE session: missing from conversation_summaries.db, but brain/transcript matches project_root
        ev_logs = ide_home / "brain" / evicted_id / ".system_generated" / "logs"
        ev_logs.mkdir(parents=True)
        (ide_home / "conversations").mkdir(parents=True)
        (ide_home / "conversations" / f"{evicted_id}.db").write_bytes(b"SQLite format 3\x00")
        (ev_logs / "transcript.jsonl").write_text(
            json.dumps({
                "step_index": 0,
                "type": "USER_INPUT",
                "status": "DONE",
                "content": f"Revisar {self.project_root.resolve()}",
            }) + "\n",
            encoding="utf-8",
        )

        # 2. Session indexed under a DIFFERENT workspace (even if transcript mentions project_root, MUST NOT leak)
        ot_logs = ide_home / "brain" / other_proj_id / ".system_generated" / "logs"
        ot_logs.mkdir(parents=True)
        (ot_logs / "transcript.jsonl").write_text(
            json.dumps({
                "step_index": 0,
                "type": "USER_INPUT",
                "status": "DONE",
                "content": f"Mentioning {self.project_root.resolve()} from another repo",
            }) + "\n",
            encoding="utf-8",
        )

        # 3. CLI fork with empty title + no transcript.jsonl yet, but step_count=184 and preview in summaries DB
        (cli_home / "brain" / cli_fork_id).mkdir(parents=True)
        (cli_home / "brain" / empty_stub_id).mkdir(parents=True)
        (cli_home / "conversations").mkdir(parents=True)
        (cli_home / "conversations" / f"{cli_fork_id}.db").write_bytes(b"SQLite format 3\x00")
        (cli_home / "conversations" / f"{empty_stub_id}.db").write_bytes(b"SQLite format 3\x00")

        ide_db = ide_home / "conversation_summaries.db"
        con = sqlite3.connect(str(ide_db))
        con.execute(
            "CREATE TABLE conversation_summaries "
            "(conversation_id TEXT, title TEXT, workspace_uris TEXT, app_data_dir TEXT, step_count INT, preview TEXT)"
        )
        other_uri = (self.temp_dir / "other_repo").resolve().as_uri()
        con.execute(
            "INSERT INTO conversation_summaries VALUES (?, ?, ?, ?, ?, ?)",
            (other_proj_id, "Other Repo", json.dumps([other_uri]), "antigravity", 10, "other"),
        )
        con.commit()
        con.close()

        cli_db = cli_home / "conversation_summaries.db"
        con2 = sqlite3.connect(str(cli_db))
        con2.execute(
            "CREATE TABLE conversation_summaries "
            "(conversation_id TEXT, title TEXT, workspace_uris TEXT, app_data_dir TEXT, step_count INT, preview TEXT)"
        )
        ws_uri = self.project_root.resolve().as_uri()
        con2.execute(
            "INSERT INTO conversation_summaries VALUES (?, ?, ?, ?, ?, ?)",
            (cli_fork_id, "", json.dumps([ws_uri]), "antigravity-cli", 184, "Sesion fork CLI real"),
        )
        con2.execute(
            "INSERT INTO conversation_summaries VALUES (?, ?, ?, ?, ?, ?)",
            (empty_stub_id, "", json.dumps([ws_uri]), "antigravity-cli", 0, ""),
        )
        con2.commit()
        con2.close()

        snap = collect_telemetry(self.project_root, claude_home=self.claude_home, antigravity_home=ide_home)
        by_id = {s.session_id: s for s in snap.sessions if s.tool == "antigravity"}
        self.assertIn(evicted_id, by_id)
        self.assertIn("agy-ide", by_id[evicted_id].meta)
        self.assertIn(cli_fork_id, by_id)
        self.assertEqual(by_id[cli_fork_id].title, "Sesion fork CLI real")
        self.assertNotIn(other_proj_id, by_id)
        self.assertNotIn(empty_stub_id, by_id)

    def test_rtk_gain_parser_handles_output_timeout_malformed_and_absent(self):
        from dass_aos.telemetry import collect_rtk_gain, parse_rtk_gain_output
        try:
            from dass_aos.tui.widgets import format_rtk_gain_banner
        except ImportError:
            format_rtk_gain_banner = None

        # 1. Valid output parsing (both plain and human-formatted k/M tokens + percentage)
        g1 = parse_rtk_gain_output("Total commands: 42\nTokens saved: 128,450 (64.2%)\n")
        self.assertTrue(g1.available)
        self.assertEqual(g1.saved_tokens, 128450)
        self.assertAlmostEqual(g1.saved_pct, 64.2, places=1)
        self.assertEqual(g1.commands, 42)

        g2 = parse_rtk_gain_output("RTK Token Savings: 18.5k tokens (71%) across 15 commands")
        self.assertTrue(g2.available)
        self.assertEqual(g2.saved_tokens, 18500)
        self.assertAlmostEqual(g2.saved_pct, 71.0, places=1)

        # 2. Malformed output never crashes
        g_bad = parse_rtk_gain_output("basura sin numeros utiles")
        self.assertTrue(g_bad.available)
        self.assertEqual(g_bad.saved_tokens, 0)
        self.assertEqual(g_bad.saved_pct, 0.0)

        # 3. Absent rtk binary (isolate global _RTK_GAIN_CACHE so later tests stay clean)
        from dass_aos import telemetry

        with mock.patch.object(telemetry, "_RTK_GAIN_CACHE", (0.0, None)):
            with mock.patch("dass_aos.telemetry.shutil.which", return_value=None):
                g_abs = collect_rtk_gain(force=True)
            self.assertFalse(g_abs.available)
            if format_rtk_gain_banner is not None:
                self.assertIn("rtk", format_rtk_gain_banner(g_abs).plain.lower())

            # 4. Timeout handled defensively
            with mock.patch("dass_aos.telemetry.shutil.which", return_value="/usr/bin/rtk"), \
                    mock.patch("dass_aos.telemetry.subprocess.run", side_effect=subprocess.TimeoutExpired(cmd="rtk", timeout=2)):
                g_to = collect_rtk_gain(force=True)
            self.assertTrue(g_to.available)
            self.assertEqual(g_to.saved_tokens, 0)

        # 5. Banner when installed with savings
        if format_rtk_gain_banner is not None:
            banner = format_rtk_gain_banner(g1).plain
            self.assertIn("Ahorro RTK", banner)
            self.assertIn("128.4k", banner)
            self.assertIn("64%", banner)

    def test_collect_telemetry_handles_permission_error_on_agent_homes(self):
        from dass_aos.telemetry import collect_telemetry

        real_exists = Path.exists
        real_is_dir = Path.is_dir
        real_is_file = Path.is_file
        blocked_roots = (str(self.claude_home), str(self.agy_home))

        def _guarded_exists(p: Path) -> bool:
            if any(str(p).startswith(r) for r in blocked_roots):
                raise PermissionError(13, "Access denied", str(p))
            return real_exists(p)

        def _guarded_is_dir(p: Path) -> bool:
            if any(str(p).startswith(r) for r in blocked_roots):
                raise PermissionError(13, "Access denied", str(p))
            return real_is_dir(p)

        def _guarded_is_file(p: Path) -> bool:
            if any(str(p).startswith(r) for r in blocked_roots):
                raise PermissionError(13, "Access denied", str(p))
            return real_is_file(p)

        with mock.patch.object(Path, "exists", _guarded_exists), \
                mock.patch.object(Path, "is_dir", _guarded_is_dir), \
                mock.patch.object(Path, "is_file", _guarded_is_file):
            snap = collect_telemetry(
                self.project_root,
                claude_home=self.claude_home,
                antigravity_home=self.agy_home,
            )
        self.assertEqual(snap.sessions, [])
        self.assertEqual(snap.tasks, [])
        self.assertIsNotNone(snap.status_report)

    def test_git_porcelain_z_and_resilient_file_diff_edge_cases(self):
        from dass_aos.telemetry import _parse_porcelain_z, collect_telemetry, read_git_file_diff

        # 1. Porcelain -z parsing: unicode, spaces, literal " -> ", renames, conflicts
        raw_z = (
            "## feat/resilient...origin/feat/resilient\x00"
            "R  nuevo diseño.md\x00viejo diseño.md\x00"
            "?? carpeta con espacios/a -> b.txt\x00"
            "UU conflicto.py\x00"
        )
        branch, changes = _parse_porcelain_z(raw_z)
        self.assertEqual(branch, "feat/resilient")
        self.assertEqual(len(changes), 3)
        self.assertEqual(changes[0].path, "nuevo diseño.md")
        self.assertEqual(changes[0].orig_path, "viejo diseño.md")
        self.assertEqual(changes[1].path, "carpeta con espacios/a -> b.txt")
        self.assertEqual(changes[2].code, "UU")

        # 2. Real git repo exercising untracked binary, empty, huge line, MM staged+unstaged, rename, delete
        subprocess.run(["git", "init"], cwd=str(self.project_root), check=True, capture_output=True)
        subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=str(self.project_root), check=True)
        subprocess.run(["git", "config", "user.name", "Test"], cwd=str(self.project_root), check=True)

        (self.project_root / "doc.md").write_text("# Título\n\nLinea 1\n", encoding="utf-8")
        (self.project_root / "orig.py").write_text("x = 1\ny = 2\n", encoding="utf-8")
        (self.project_root / "gone.md").write_text("# Borrar\n", encoding="utf-8")
        subprocess.run(["git", "add", "doc.md", "orig.py", "gone.md"], cwd=str(self.project_root), check=True)
        subprocess.run(["git", "commit", "-m", "init"], cwd=str(self.project_root), check=True, capture_output=True)

        # Untracked binary
        (self.project_root / "logo.png").write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR" + b"\x00" * 64)
        bin_diff = read_git_file_diff(self.project_root, "logo.png")
        self.assertIn("=== BINARIO ===", bin_diff)
        self.assertIn(".png", bin_diff)

        # Untracked empty
        (self.project_root / "vacio.txt").write_text("", encoding="utf-8")
        empty_diff = read_git_file_diff(self.project_root, "vacio.txt")
        self.assertIn("=== ARCHIVO NUEVO (vacío) ===", empty_diff)

        # Untracked markdown & huge minified single line
        (self.project_root / "nuevo.md").write_text("# Nuevo doc\n\nContenido\n", encoding="utf-8")
        md_new_diff = read_git_file_diff(self.project_root, "nuevo.md")
        self.assertTrue(md_new_diff.startswith("=== ARCHIVO NUEVO (untracked) ==="))
        self.assertIn("+# Nuevo doc", md_new_diff)

        (self.project_root / "bundle.min.js").write_text("var a='" + ("x" * 5000) + "';\n", encoding="utf-8")
        min_diff = read_git_file_diff(self.project_root, "bundle.min.js")
        self.assertIn("chars)", min_diff)

        # Staged + Unstaged (MM)
        (self.project_root / "doc.md").write_text("# Título\n\nLinea 1 staged\n", encoding="utf-8")
        subprocess.run(["git", "add", "doc.md"], cwd=str(self.project_root), check=True)
        (self.project_root / "doc.md").write_text("# Título\n\nLinea 1 staged\nLinea 2 unstaged\n", encoding="utf-8")
        mm_diff = read_git_file_diff(self.project_root, "doc.md")
        self.assertIn("=== STAGED (índice) ===", mm_diff)
        self.assertIn("=== UNSTAGED (working tree) ===", mm_diff)

        # Rename (R)
        subprocess.run(["git", "mv", "orig.py", "renombrado.py"], cwd=str(self.project_root), check=True)
        ren_diff = read_git_file_diff(self.project_root, "renombrado.py", orig_path="orig.py")
        self.assertIn("rename from orig.py", ren_diff)
        self.assertIn("rename to renombrado.py", ren_diff)

        # Delete (D)
        (self.project_root / "gone.md").unlink()
        del_diff = read_git_file_diff(self.project_root, "gone.md")
        self.assertIn("deleted file mode", del_diff)

        # Collect snapshot picks up orig_path cleanly via -z
        snap = collect_telemetry(self.project_root, claude_home=self.claude_home, antigravity_home=self.agy_home)
        by_path = {c.path: c for c in snap.git.changes}
        self.assertIn("renombrado.py", by_path)
        self.assertEqual(by_path["renombrado.py"].orig_path, "orig.py")

    def test_normalize_model_name_always_lowercase(self):
        from dass_aos.telemetry import _normalize_model_name

        self.assertEqual(_normalize_model_name("Claude-Sonnet-4-6-20251001", "claude-code"), "claude-sonnet-4-6")
        self.assertEqual(_normalize_model_name("models/Gemini-2.5-Pro", "antigravity"), "gemini-2.5-pro")
        self.assertEqual(_normalize_model_name("MODEL_PLACEHOLDER_M26", "antigravity"), "model_placeholder_m26")
        self.assertEqual(_normalize_model_name("AUTO", "claude-code"), "claude (default)")
        self.assertEqual(_normalize_model_name("", "antigravity"), "gemini (antigravity)")

    def test_format_local_hms_converts_utc_iso_to_local_time(self):
        import datetime as dt

        from dass_aos.telemetry import _format_local_hms

        utc_iso = "2026-11-24T19:58:12Z"
        expected = dt.datetime.fromtimestamp(
            dt.datetime(2026, 11, 24, 19, 58, 12, tzinfo=dt.timezone.utc).timestamp()
        ).strftime("%H:%M:%S")
        self.assertEqual(_format_local_hms(utc_iso), expected)
        self.assertEqual(_format_local_hms(""), "--:--:--")

    def test_claude_workflows_parse_rich_runs_inflight_journals_errors_and_script_meta(self):
        from dass_aos.telemetry import _encode_claude_cwd, collect_telemetry

        proj_dir = self.claude_home / "projects" / _encode_claude_cwd(self.project_root)
        sess_id = "sess-rich-wf"
        sdir = proj_dir / sess_id
        (sdir / "workflows").mkdir(parents=True)
        (sdir / "subagents" / "workflows" / "wf_live-002").mkdir(parents=True)
        (sdir / "tool-results").mkdir(parents=True)

        # 1) Completed multi-phase workflow with parallel agents, tokens, and logs
        (sdir / "workflows" / "wf_done-001.json").write_text(
            json.dumps({
                "runId": "wf_done-001",
                "timestamp": "2026-11-26T18:23:50.157Z",
                "taskId": "wvzylu7q8",
                "workflowName": "matriz-v2-roles",
                "summary": "Rehace la matriz de perfiles con verificación",
                "status": "completed",
                "startTime": 1795715793834,
                "durationMs": 1635976,
                "agentCount": 3,
                "totalTokens": 450000,
                "totalToolCalls": 48,
                "defaultModel": "claude-opus-5-5",
                "logs": ["HU: 2/2 módulos listos"],
                "phases": [
                    {"title": "HU", "detail": "un agente por módulo"},
                    {"title": "Critico", "detail": "chequeo mecánico"},
                ],
                "workflowProgress": [
                    {"type": "workflow_phase", "index": 1, "title": "HU"},
                    {"type": "workflow_phase", "index": 2, "title": "Critico"},
                    {
                        "type": "workflow_agent",
                        "index": 1,
                        "label": "HU:CONT",
                        "phaseIndex": 1,
                        "phaseTitle": "HU",
                        "agentId": "a111",
                        "model": "claude-opus-5-5",
                        "state": "done",
                        "startedAt": 1795715794000,
                        "durationMs": 120000,
                        "tokens": 200000,
                        "toolCalls": 20,
                        "lastToolName": "StructuredOutput",
                        "resultPreview": '{"summary": "- CONT: 7 roles revisados"}',
                    },
                    {
                        "type": "workflow_agent",
                        "index": 2,
                        "label": "HU:FACT",
                        "phaseIndex": 1,
                        "phaseTitle": "HU",
                        "agentId": "a222",
                        "model": "claude-opus-5-5",
                        "state": "done",
                        "startedAt": 1795715795000,
                        "durationMs": 130000,
                        "tokens": 150000,
                        "toolCalls": 16,
                        "resultPreview": '{"modulo": "FACT", "filas_cambiadas": 22}',
                    },
                    {
                        "type": "workflow_agent",
                        "index": 3,
                        "label": "matriz:critico",
                        "phaseIndex": 2,
                        "phaseTitle": "Critico",
                        "agentId": "a333",
                        "model": "claude-opus-5-5",
                        "state": "done",
                        "startedAt": 1795717205000,
                        "durationMs": 80000,
                        "tokens": 100000,
                        "toolCalls": 12,
                        "resultPreview": '{"summary": "- Chequeo 0 errores"}',
                    },
                ],
            }),
            encoding="utf-8",
        )

        # 2) In-flight running workflow (only initial launch stub in wf_*.json + live journal.jsonl + subagent transcript)
        script_live = (
            "export const meta = {\n"
            "  name: 'plan-004-live',\n"
            "  description: 'Ejecución en vivo de F2 y 4R',\n"
            "  phases: [{ title: 'F2', detail: 'implementación' }, { title: 'F2 4R', detail: '4 lentes' }],\n"
            "}\n"
        )
        (sdir / "workflows" / "wf_live-002.json").write_text(
            json.dumps({
                "runId": "wf_live-002",
                "timestamp": "2026-11-26T19:50:00.000Z",
                "taskId": "wlive999",
                "script": script_live,
            }),
            encoding="utf-8",
        )
        live_sub_dir = sdir / "subagents" / "workflows" / "wf_live-002"
        (live_sub_dir / "journal.jsonl").write_text(
            "\n".join([
                json.dumps({"type": "launched"}),
                json.dumps({"type": "started", "agentId": "ag_done", "label": "F2:impl", "phase": "F2"}),
                json.dumps({"type": "result", "agentId": "ag_done", "result": {"summary": "F2 implementado OK"}}),
                json.dumps({"type": "started", "agentId": "ag_run", "label": "F2:risk", "phase": "F2 4R"}),
            ]) + "\n",
            encoding="utf-8",
        )
        (live_sub_dir / "agent-ag_run.meta.json").write_text(
            json.dumps({
                "agentType": "workflow-subagent",
                "description": "F2:risk",
                "workflowPhase": "F2 4R",
                "model": "claude-opus-5-5",
                "inWorkflowRun": True,
            }),
            encoding="utf-8",
        )
        (live_sub_dir / "agent-ag_run.jsonl").write_text(
            json.dumps({
                "type": "assistant",
                "requestId": "req-wf-sub-1",
                "timestamp": "2026-11-26T19:52:10Z",
                "message": {
                    "id": "msg-wf-sub-1",
                    "model": "claude-opus-5-5",
                    "usage": {"input_tokens": 500, "output_tokens": 120},
                    "content": [{"type": "tool_use", "name": "Grep", "input": {"pattern": "outbox"}}],
                },
            }) + "\n",
            encoding="utf-8",
        )

        # 3) Completed JSON where all agents failed (quota/rate limit) -> status must be "failed", not green "finished"
        (sdir / "workflows" / "wf_err-003.json").write_text(
            json.dumps({
                "runId": "wf_err-003",
                "timestamp": "2026-11-26T19:58:30.008Z",
                "taskId": "wa91xuiur",
                "workflowName": "aplicar-respuestas",
                "summary": "Aplica respuestas a matriz v2",
                "status": "completed",
                "startTime": 1795723049106,
                "durationMs": 60738,
                "agentCount": 1,
                "logs": ["[aplicar] failed: You've hit your 5-hour limit"],
                "phases": [{"title": "Aplicar"}],
                "workflowProgress": [
                    {"type": "workflow_phase", "index": 1, "title": "Aplicar"},
                    {
                        "type": "workflow_agent",
                        "index": 1,
                        "label": "aplicar",
                        "phaseIndex": 1,
                        "phaseTitle": "Aplicar",
                        "agentId": "aerr1",
                        "state": "error",
                        "error": "You've hit your 5-hour limit",
                        "durationMs": 55873,
                        "tokens": 107950,
                        "toolCalls": 6,
                    },
                ],
                "totalTokens": 107950,
                "totalToolCalls": 6,
            }),
            encoding="utf-8",
        )

        # Spilled tool-result output should not outrank workflows or duplicate tracked taskIds
        (sdir / "tool-results" / "bb8y7.txt").write_text("1\tlinea de salida larga\n", encoding="utf-8")

        # Main session JSONL invokes Workflow via inline `script` (no scriptPath)
        (proj_dir / f"{sess_id}.jsonl").write_text(
            "\n".join([
                json.dumps({"type": "ai-title", "aiTitle": "Orden de fases 004 y 003", "sessionId": sess_id}),
                json.dumps({
                    "type": "assistant",
                    "timestamp": "2026-11-26T19:50:00Z",
                    "message": {
                        "content": [
                            {"type": "tool_use", "id": "tu_live", "name": "Workflow", "input": {"script": script_live}},
                        ]
                    },
                }),
                json.dumps({
                    "type": "user",
                    "timestamp": "2026-11-26T19:50:01Z",
                    "message": {
                        "content": [
                            {
                                "type": "tool_result",
                                "tool_use_id": "tu_live",
                                "content": "Workflow launched in background. Task ID: wlive999",
                            }
                        ]
                    },
                }),
            ]) + "\n",
            encoding="utf-8",
        )

        snap = collect_telemetry(self.project_root, claude_home=self.claude_home, antigravity_home=self.agy_home)
        cc = next(s for s in snap.sessions if s.session_id == sess_id)

        # Never falls back to generic "Workflow: workflow"
        self.assertFalse(any(w.strip().lower() == "workflow: workflow" for w in cc.workflows))
        self.assertTrue(any("matriz-v2-roles" in w for w in cc.workflows))
        self.assertTrue(any("plan-004-live" in w for w in cc.workflows))
        self.assertTrue(any("aplicar-respuestas" in w for w in cc.workflows))

        wf_tasks = [t for t in cc.tasks if t.kind == "workflow"]
        # Deduplicated: 3 workflows total (tu_live merged with wf_live-002 via wlive999 / name)
        self.assertEqual(len(wf_tasks), 3)
        by_name = {t.title: t for t in wf_tasks}

        done_wf = next(v for k, v in by_name.items() if "matriz-v2-roles" in k)
        self.assertEqual(done_wf.status, "finished")
        self.assertEqual(len(done_wf.phases), 2)
        self.assertEqual(len(done_wf.phases[0].agents), 2)
        self.assertEqual(done_wf.total_tokens, 450000)
        self.assertEqual(done_wf.tool_calls, 48)

        live_wf = next(v for k, v in by_name.items() if "plan-004-live" in k)
        self.assertEqual(live_wf.status, "running")
        self.assertEqual(len(live_wf.phases), 2)
        self.assertEqual(live_wf.phases[0].status, "done")
        self.assertEqual(live_wf.phases[1].status, "running")
        run_ag = next(a for a in live_wf.subagents if a.label == "F2:risk")
        self.assertEqual(run_ag.state, "running")
        self.assertEqual(run_ag.last_tool, "Grep")

        err_wf = next(v for k, v in by_name.items() if "aplicar-respuestas" in k)
        self.assertEqual(err_wf.status, "failed")
        self.assertIn("5-hour limit", err_wf.error)

        # Workflows appear ahead of spilled tool-results output files
        self.assertEqual(cc.tasks[0].kind, "workflow")
        # Tokens from BOTH completed wf_*.json (450000 + 107950) AND in-flight subagent (500) are attributed to snap.tokens
        self.assertGreaterEqual(snap.tokens.input_tokens, 450000 + 107950 + 500)

        # Corrupt field types in a wf_*.json must degrade gracefully without crashing collect_telemetry
        (sdir / "workflows" / "wf_corrupt-999.json").write_text(
            json.dumps({
                "runId": "wf_corrupt-999",
                "totalTokens": {"bad": 1},
                "durationMs": "nan-text",
                "logs": "not-a-list",
                "workflowProgress": "corrupt",
            }),
            encoding="utf-8",
        )
        snap_corrupt = collect_telemetry(self.project_root, claude_home=self.claude_home, antigravity_home=self.agy_home)
        self.assertTrue(snap_corrupt.sessions)

    def test_claude_permission_mode_auto_suppresses_false_pending_but_keeps_explicit_prompts(self):
        from dass_aos.telemetry import _encode_claude_cwd, collect_telemetry

        proj_dir = self.claude_home / "projects" / _encode_claude_cwd(self.project_root)
        proj_dir.mkdir(parents=True, exist_ok=True)

        # 1. Session in `auto` mode with an in-flight Bash tool_use -> running, NOT pending
        s_auto = proj_dir / "sess-auto-bash.jsonl"
        s_auto.write_text(
            "\n".join([
                json.dumps({
                    "type": "user",
                    "permissionMode": "auto",
                    "message": {"role": "user", "content": "Ejecuta el comando en docker"},
                }),
                json.dumps({
                    "type": "assistant",
                    "message": {
                        "id": "msg-a1",
                        "stop_reason": "tool_use",
                        "content": [{
                            "type": "tool_use",
                            "id": "tu-bash-1",
                            "name": "Bash",
                            "input": {"command": "docker exec web python manage.py migrate"},
                        }],
                    },
                }),
            ]) + "\n",
            encoding="utf-8",
        )

        # 2. Session in `auto` mode with AskUserQuestion -> STILL pending
        s_auto_ask = proj_dir / "sess-auto-ask.jsonl"
        s_auto_ask.write_text(
            "\n".join([
                json.dumps({
                    "type": "user",
                    "permissionMode": "auto",
                    "message": {"role": "user", "content": "Analiza el plan"},
                }),
                json.dumps({
                    "type": "assistant",
                    "message": {
                        "id": "msg-a2",
                        "stop_reason": "tool_use",
                        "content": [{
                            "type": "tool_use",
                            "id": "tu-ask-1",
                            "name": "AskUserQuestion",
                            "input": {"questions": [{"question": "¿Confirmas migración?"}]},
                        }],
                    },
                }),
            ]) + "\n",
            encoding="utf-8",
        )

        # 3. Session in `acceptEdits` mode with Edit -> running (not pending)
        s_edits = proj_dir / "sess-accept-edits.jsonl"
        s_edits.write_text(
            "\n".join([
                json.dumps({
                    "type": "user",
                    "permissionMode": "acceptEdits",
                    "message": {"role": "user", "content": "Edita el archivo"},
                }),
                json.dumps({
                    "type": "assistant",
                    "message": {
                        "id": "msg-e1",
                        "stop_reason": "tool_use",
                        "content": [{
                            "type": "tool_use",
                            "id": "tu-edit-1",
                            "name": "Edit",
                            "input": {"file_path": str(self.project_root / "app.py")},
                        }],
                    },
                }),
            ]) + "\n",
            encoding="utf-8",
        )

        # 4. Session in `default` mode: Read -> running, Bash -> pending
        s_def_read = proj_dir / "sess-default-read.jsonl"
        s_def_read.write_text(
            json.dumps({
                "type": "assistant",
                "message": {
                    "id": "msg-r1",
                    "stop_reason": "tool_use",
                    "content": [{
                        "type": "tool_use",
                        "id": "tu-read-1",
                        "name": "Read",
                        "input": {"file_path": str(self.project_root / "README.md")},
                    }],
                },
            }) + "\n",
            encoding="utf-8",
        )
        s_def_bash = proj_dir / "sess-default-bash.jsonl"
        s_def_bash.write_text(
            json.dumps({
                "type": "assistant",
                "message": {
                    "id": "msg-b1",
                    "stop_reason": "tool_use",
                    "content": [{
                        "type": "tool_use",
                        "id": "tu-bash-2",
                        "name": "Bash",
                        "input": {"command": "pytest"},
                    }],
                },
            }) + "\n",
            encoding="utf-8",
        )

        # 5. Parallel tool_use [AskUserQuestion, Grep] in auto mode -> Grep must NOT mask AskUserQuestion
        s_parallel = proj_dir / "sess-parallel-ask-grep.jsonl"
        s_parallel.write_text(
            "\n".join([
                json.dumps({
                    "type": "user",
                    "permissionMode": "auto",
                    "message": {"role": "user", "content": "Consulta y pregunta"},
                }),
                json.dumps({
                    "type": "assistant",
                    "message": {
                        "id": "msg-p1",
                        "stop_reason": "tool_use",
                        "content": [
                            {
                                "type": "tool_use",
                                "id": "tu-p-ask",
                                "name": "AskUserQuestion",
                                "input": {"questions": [{"question": "¿Proceder con deploy?"}]},
                            },
                            {
                                "type": "tool_use",
                                "id": "tu-p-grep",
                                "name": "Grep",
                                "input": {"pattern": "TODO"},
                            },
                        ],
                    },
                }),
            ]) + "\n",
            encoding="utf-8",
        )

        snap = collect_telemetry(self.project_root, claude_home=self.claude_home, antigravity_home=self.agy_home)
        by_id = {s.session_id: s for s in snap.sessions if s.tool == "claude-code"}

        self.assertEqual(by_id["sess-auto-bash"].status, "running")
        self.assertEqual(by_id["sess-auto-bash"].pending_reason, "")
        self.assertEqual(by_id["sess-auto-bash"].permission_mode, "auto")

        self.assertEqual(by_id["sess-auto-ask"].status, "pending")
        self.assertIn("Confirmas migración", by_id["sess-auto-ask"].pending_reason)

        self.assertEqual(by_id["sess-parallel-ask-grep"].status, "pending")
        self.assertIn("Proceder con deploy", by_id["sess-parallel-ask-grep"].pending_reason)

        self.assertEqual(by_id["sess-accept-edits"].status, "running")
        self.assertEqual(by_id["sess-accept-edits"].pending_reason, "")

        self.assertEqual(by_id["sess-default-read"].status, "running")
        self.assertEqual(by_id["sess-default-bash"].status, "pending")
        self.assertIn("Bash", by_id["sess-default-bash"].pending_reason)

        # Verify _normalize_path_str always emits forward slashes (even on Windows)
        from dass_aos.telemetry import _normalize_path_str
        norm_p = _normalize_path_str(str(self.project_root / "sub"))
        self.assertNotIn("\\", norm_p)
        self.assertTrue(norm_p.startswith(_normalize_path_str(str(self.project_root)) + "/"))

        # Also verify include_tokens=False preserves prev_snapshot.tokens without rescanning
        snap_fast = collect_telemetry(
            self.project_root,
            claude_home=self.claude_home,
            antigravity_home=self.agy_home,
            prev_snapshot=snap,
            include_slow=False,
            include_git=False,
            include_tokens=False,
        )
        self.assertIs(snap_fast.tokens, snap.tokens)

    def test_json_loads_parity_with_orjson_and_stdlib_fallback(self):
        from dass_aos import telemetry

        # Arrange
        valid_bytes = b'{"msg": "hola caf\xc3\xa9", "n": 42}'
        valid_str = '{"msg": "hola café", "n": 42}'
        invalid_utf8_json = b'{"msg": "bad-\xff-byte"}'
        corrupt_str = "{not json"

        # Act / Assert (current backend, orjson when installed)
        self.assertEqual(telemetry._json_loads(valid_bytes), {"msg": "hola café", "n": 42})
        self.assertEqual(telemetry._json_loads(valid_str), {"msg": "hola café", "n": 42})
        self.assertIn("bad-", telemetry._json_loads(invalid_utf8_json)["msg"])
        import math

        # NaN triggers fallback to stdlib json.loads under orjson
        self.assertTrue(math.isnan(telemetry._json_loads('{"x": NaN}')["x"]))
        # 64-bit integer exact parity
        max_i64 = (1 << 63) - 1
        self.assertEqual(telemetry._json_loads(f'{{"b": {max_i64}}}')["b"], max_i64)
        with self.assertRaises(json.JSONDecodeError):
            telemetry._json_loads(corrupt_str)

        # Act / Assert (forced stdlib fallback)
        with mock.patch.object(telemetry, "_orjson", None):
            self.assertEqual(telemetry._json_loads(valid_bytes), {"msg": "hola café", "n": 42})
            self.assertEqual(telemetry._json_loads(valid_str), {"msg": "hola café", "n": 42})
            self.assertIn("bad-", telemetry._json_loads(invalid_utf8_json)["msg"])
            with self.assertRaises(json.JSONDecodeError):
                telemetry._json_loads(corrupt_str)





