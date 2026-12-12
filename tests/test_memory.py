"""Tests for memory refresh and gotchas."""
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from dass_aos.constants import AOS_DIR_NAME
from dass_aos.memory import list_recent_gotchas, list_recent_lessons, missing_dependencies, run_memory_refresh


class TestMemory(unittest.TestCase):
    def setUp(self):
        self.temp_dir = Path(tempfile.mkdtemp())
        self.gotchas_dir = self.temp_dir / AOS_DIR_NAME / "knowledge" / "gotchas"
        self.gotchas_dir.mkdir(parents=True, exist_ok=True)

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_resources_line_claude_shows_time_limits_and_recent_tokens(self):
        import json
        import time

        from dass_aos.memory import resources_line
        from dass_aos.telemetry import _encode_claude_cwd

        home = self.temp_dir / "claude_home"
        now = time.time()
        home.mkdir()
        (home / "aos-rate-limits.json").write_text(json.dumps({
            "five_hour": {"used_percentage": 72.4, "resets_at": now + 4800},
            "seven_day": {"used_percentage": 41, "resets_at": now + 86400},
        }), encoding="utf-8")
        proj = home / "projects" / _encode_claude_cwd(self.temp_dir.resolve())
        proj.mkdir(parents=True)
        usage = {"input_tokens": 1000, "output_tokens": 500, "cache_read_input_tokens": 0}
        (proj / "s1.jsonl").write_text(json.dumps({
            "type": "assistant", "requestId": "r1",
            "message": {"id": "m1", "model": "claude-opus-5-5", "usage": usage, "content": []},
        }) + "\n", encoding="utf-8")
        subs = proj / "s1" / "subagents"
        subs.mkdir(parents=True)
        (subs / "agent-a.jsonl").write_text(json.dumps({
            "type": "assistant", "requestId": "r2",
            "message": {"id": "m2", "model": "claude-opus-5-5", "usage": usage, "content": []},
        }) + "\n", encoding="utf-8")

        line = resources_line(self.temp_dir, tool="claude-code", claude_home=home)
        self.assertRegex(line, r"hora \d{4}-\d{2}-\d{2} \d{2}:\d{2}")
        self.assertIn("5h 72%", line)
        self.assertIn("7d 41%", line)
        self.assertIn("sesiones activas 24h 3.0k", line)  # main 1.5k + subagent 1.5k

    def test_resources_line_degrades_without_sources_and_for_antigravity(self):
        from dass_aos.memory import resources_line

        empty = self.temp_dir / "empty_home"
        line = resources_line(self.temp_dir, tool="claude-code", claude_home=empty)
        self.assertTrue(line.startswith("hora "))
        self.assertNotIn("5h", line)
        self.assertNotIn("tokens", line)
        agy = resources_line(self.temp_dir, tool="antigravity", claude_home=empty)
        self.assertNotIn("Claude", agy)

    def test_refresh_includes_resources_section(self):
        with mock.patch("dass_aos.memory.resources_line", return_value="hora 2026-12-11 10:00"):
            out = run_memory_refresh(self.temp_dir)
            brief = run_memory_refresh(self.temp_dir, brief=True)
        self.assertIn("Recursos", out)
        self.assertIn("hora 2026-12-11 10:00", out)
        self.assertIn("hora 2026-12-11 10:00", brief)

    def test_lessons_ledger_skips_header_and_placeholders(self):
        lessons_dir = self.temp_dir / AOS_DIR_NAME / "knowledge" / "lessons"
        lessons_dir.mkdir(parents=True, exist_ok=True)
        (lessons_dir / "LEDGER.md").write_text(
            "| Fecha | Artefacto tocado | Evidencia | Efecto |\n"
            "|---|---|---|---|\n"
            "| 2026-01-01 | `<artefacto>` | `<comando>` | `<efecto>` |\n"
            "| 2026-10-19 | `dass_aos/doctor.py` | `aos doctor` (0 errores) | Un check honesto no genera ruido |\n",
            encoding="utf-8",
        )
        lessons = list_recent_lessons(self.temp_dir)
        self.assertEqual(len(lessons), 1)
        self.assertIn("dass_aos/doctor.py", lessons[0])
        self.assertIn("Un check honesto", lessons[0])
        self.assertNotIn("<artefacto>", lessons[0])

    def test_gotchas_extraction_and_utf8(self):
        # Create a gotcha with utf-8 / accents and arrows
        gotcha_file = self.gotchas_dir / "async-outbox-trap.md"
        gotcha_file.write_text(
            "---\n"
            "title: 'Trampa del Outbox sin drenar'\n"
            "---\n\n"
            "# Trampa del Outbox\n"
            "No olvidar drenar los eventos -> de lo contrario hay inconsistencia.\n",
            encoding="utf-8",
        )

        gotchas = list_recent_gotchas(self.temp_dir, limit=5)
        self.assertEqual(len(gotchas), 1)
        self.assertEqual(gotchas[0][0], "Trampa del Outbox sin drenar")

        # Run memory refresh without throwing UnicodeEncodeError
        output = run_memory_refresh(self.temp_dir)
        self.assertIn("Trampa del Outbox sin drenar", output)
        self.assertIn("async-outbox-trap.md", output)

    def test_gotchas_open_first_by_severity_then_newest(self):
        import os
        specs = [
            ("baja-nueva", "low", "vigente", 400),
            ("alta-vieja", "high", "vigente", 100),
            ("alta-nueva", "high", "parcial", 300),
            ("alta-resuelta", "high", "resuelta", 500),
            ("sin-gravedad", "", "", 600),
        ]
        for name, severity, status, mtime in specs:
            path = self.gotchas_dir / f"{name}.md"
            path.write_text(
                f"---\ntitle: {name}\nseverity: {severity}\nstatus: {status}\n---\n", encoding="utf-8"
            )
            os.utime(path, (mtime, mtime))
        titles = [g[0] for g in list_recent_gotchas(self.temp_dir, limit=5)]
        self.assertEqual(titles, ["alta-nueva", "alta-vieja", "baja-nueva", "sin-gravedad", "alta-resuelta"])

    def test_missing_dependencies_only_when_they_apply(self):
        with mock.patch("dass_aos.memory.check_tool_installed", return_value=None):
            names = [name for name, _ in missing_dependencies(self.temp_dir)]
            self.assertEqual(names, ["semgrep", "codebase-memory-mcp"])  # no IaC -> no checkov
            (self.temp_dir / "main.tf").write_text("", encoding="utf-8")
            self.assertIn("checkov", [name for name, _ in missing_dependencies(self.temp_dir)])
        with mock.patch("dass_aos.memory.check_tool_installed", return_value="/bin/x"):
            self.assertEqual(missing_dependencies(self.temp_dir), [])

    def test_design_doc_is_not_the_active_plan(self):
        active = self.temp_dir / AOS_DIR_NAME / "plans" / "active"
        active.mkdir(parents=True)
        (active / "001-x.design.md").write_text("# Diseño X\n", encoding="utf-8")
        (active / "001-x.md").write_text("# Plan X\n- [ ] Fase 1: algo\n", encoding="utf-8")
        output = run_memory_refresh(self.temp_dir)
        self.assertIn("001-x.md)", output)
        self.assertNotIn("001-x.design.md", output)

    def test_playwright_cli_only_with_web_frontend(self):
        def names():
            return [name for name, _ in missing_dependencies(self.temp_dir)]

        with mock.patch("dass_aos.memory.check_tool_installed", return_value=None):
            self.assertNotIn("playwright-cli", names())
            (self.temp_dir / "htmlcov").mkdir()
            (self.temp_dir / "htmlcov" / "index.html").write_text("", encoding="utf-8")
            self.assertNotIn("playwright-cli", names())  # coverage report is not a frontend
            (self.temp_dir / "web").mkdir()
            (self.temp_dir / "web" / "package.json").write_text("{}", encoding="utf-8")
            self.assertIn("playwright-cli", names())
        # CLI present, Claude Code adapted, skill nowhere -> warn about the skill
        native = self.temp_dir / AOS_DIR_NAME / "native"
        native.mkdir(parents=True)
        (native / "claude-code.json").write_text("{}", encoding="utf-8")
        with mock.patch("dass_aos.memory.check_tool_installed", return_value="/bin/x"), \
                mock.patch("dass_aos.memory.Path.home", return_value=self.temp_dir / "home"):
            self.assertEqual(names(), ["skill playwright-cli (Claude Code)", "modern-web-guidance (Chrome)"])
            (self.temp_dir / ".claude" / "skills" / "playwright-cli").mkdir(parents=True)
            (self.temp_dir / ".agents" / "skills" / "modern-web-guidance").mkdir(parents=True)
            self.assertEqual(names(), [])

    def test_rtk_dependency_hint_respects_config_toggle(self):
        config = self.temp_dir / AOS_DIR_NAME / "config.json"
        config.parent.mkdir(parents=True, exist_ok=True)
        with mock.patch("dass_aos.memory.check_tool_installed", return_value=None):
            # When rtk is not explicitly disabled, missing_dependencies does not spam unless checked via rtk_status,
            # or if reported in missing_dependencies, it disappears when rtk: false.
            from dass_aos.memory import rtk_status

            info = rtk_status(self.temp_dir)
            self.assertFalse(info["installed"])
            self.assertTrue(info["enabled"])
            self.assertFalse(info["global_claude_hook"])

            config.write_text('{"rtk": false}', encoding="utf-8")
            info_disabled = rtk_status(self.temp_dir)
            self.assertFalse(info_disabled["enabled"])


if __name__ == "__main__":
    unittest.main()
