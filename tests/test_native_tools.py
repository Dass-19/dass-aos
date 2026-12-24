"""Tests for the Claude Code and Antigravity generators (ADR-005)."""
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from dass_aos.bootstrap import init_project
from dass_aos.constants import AOS_DIR_NAME
from dass_aos.native.antigravity import AntigravityAdapter, refresh_hook
from dass_aos.native.claude import ClaudeAdapter
from dass_aos.native.sources import split_frontmatter
from dass_aos.sync import build_managed_block

NEUTRAL = ("mcp:", "shell:", "read", "search", "edit", "write", "web")


class ToolTestCase(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.home = self.root / "home"
        (self.root / ".git").mkdir()
        init_project(self.root, project_name="demo", tools=["claude-code", "antigravity"])
        patcher = mock.patch("pathlib.Path.home", return_value=self.home)
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def front(self, rel):
        return split_frontmatter((self.root / rel).read_text(encoding="utf-8"))[0]


class TestClaudeAdapter(ToolTestCase):
    def test_roles_restricted_by_blocklist_never_neutral_vocabulary(self):
        ClaudeAdapter(self.root).run(yes=True)
        for agent in (self.root / ".claude" / "agents").glob("*.md"):
            for line in self.front(agent.relative_to(self.root)).splitlines():
                if line.startswith(("disallowedTools:", "tools:")):
                    values = [v.strip() for v in line.split(":", 1)[1].split(",")]
                    self.assertFalse([v for v in values if v.startswith(NEUTRAL)], agent.name)
        self.assertNotIn("\ntools:", self.front(".claude/agents/reviewer.md"))  # an allowlist would drop MCP

    def test_reviewer_cannot_edit_but_keeps_shell_and_mcp(self):
        ClaudeAdapter(self.root).run(yes=True)
        line = next(x for x in self.front(".claude/agents/reviewer.md").splitlines() if x.startswith("disallowedTools:"))
        blocked = {v.strip() for v in line.split(":", 1)[1].split(",")}
        self.assertTrue({"Edit", "Write", "NotebookEdit"} <= blocked)
        self.assertFalse({"Bash", "Read", "Grep"} & blocked)
        self.assertFalse([b for b in blocked if b.startswith("mcp__")])
        body = (self.root / ".claude" / "agents" / "reviewer.md").read_text(encoding="utf-8")
        self.assertIn("`git`", body)  # shell:git kept as convention
        self.assertEqual(body.count("DASS-AOS-GENERATED"), 1)

    def test_only_delegable_roles_become_subagents(self):
        ClaudeAdapter(self.root).run(yes=True)
        names = {p.stem for p in (self.root / ".claude" / "agents").glob("*.md")}
        self.assertEqual(names, {"reviewer", "adversarial-verifier", "security-auditor"})
        self.assertTrue((self.root / AOS_DIR_NAME / "agents" / "app-builder.md").exists())  # still on-demand doc

    def test_role_losing_delegable_is_pruned_on_regenerate(self):
        ClaudeAdapter(self.root).run(yes=True)
        role = self.root / AOS_DIR_NAME / "agents" / "reviewer.md"
        role.write_text(role.read_text(encoding="utf-8").replace("delegable: true", "delegable: false"), encoding="utf-8")
        ClaudeAdapter(self.root).run(yes=True)
        self.assertFalse((self.root / ".claude" / "agents" / "reviewer.md").exists())

    def test_skills_only_applicable_and_without_adapt_native(self):
        ClaudeAdapter(self.root).run(yes=True)
        names = {p.parent.name for p in (self.root / ".claude" / "skills").glob("*/SKILL.md")}
        self.assertIn("live-verify", names)
        self.assertNotIn("adapt-native", names)
        self.assertNotIn("db-migration-check", names)  # applies_when: no migrations here

    def test_session_start_hook_merges_keeping_foreign_settings(self):
        settings = self.root / ".claude" / "settings.local.json"
        settings.parent.mkdir(parents=True)
        foreign = {"matcher": "startup", "hooks": [{"type": "command", "command": "echo hola"}]}
        settings.write_text(json.dumps({"permissions": {"allow": ["Bash(ls)"]}, "hooks": {"SessionStart": [foreign]}}), encoding="utf-8")
        ClaudeAdapter(self.root).run(yes=True)
        ClaudeAdapter(self.root).run(yes=True)
        data = json.loads(settings.read_text(encoding="utf-8"))
        self.assertEqual(data["permissions"], {"allow": ["Bash(ls)"]})
        self.assertEqual(data["hooks"]["SessionStart"][0], foreign)
        self.assertEqual(len(data["hooks"]["SessionStart"]), 2)
        self.assertIn("dass_aos refresh", json.dumps(data["hooks"]["SessionStart"][1]))

    def test_mixed_session_start_group_keeps_user_hook(self):
        settings = self.root / ".claude" / "settings.local.json"
        settings.parent.mkdir(parents=True)
        mixed = {"matcher": "startup", "hooks": [{"command": "python -m dass_aos refresh"}, {"command": "echo USER"}]}
        settings.write_text(json.dumps({"hooks": {"SessionStart": [mixed]}}), encoding="utf-8")
        ClaudeAdapter(self.root).run(yes=True)
        self.assertIn("echo USER", settings.read_text(encoding="utf-8"))

    def test_settings_with_bom_merged_and_invalid_json_untouched(self):
        settings = self.root / ".claude" / "settings.local.json"
        settings.parent.mkdir(parents=True)
        settings.write_bytes("﻿".encode("utf-8") + b'{"permissions": {"deny": ["Read(./.env)"]}}')
        ClaudeAdapter(self.root).run(yes=True)
        data = json.loads(settings.read_text(encoding="utf-8"))
        self.assertEqual(data["permissions"], {"deny": ["Read(./.env)"]})
        self.assertIn("SessionStart", data["hooks"])
        settings.write_text('{"hooks": [', encoding="utf-8")
        adapter = ClaudeAdapter(self.root)
        adapter.run(yes=True)  # no crash: warns and leaves the file alone
        self.assertEqual(settings.read_text(encoding="utf-8"), '{"hooks": [')
        self.assertTrue(any("JSON ilegible" in w for w in adapter.warnings))
        self.assertTrue((self.root / AOS_DIR_NAME / "native" / "claude-code.json").exists())

    def test_pending_hook_change_stays_in_manifest_and_gitignore(self):
        ClaudeAdapter(self.root).run(yes=True)
        settings = self.root / ".claude" / "settings.local.json"
        data = json.loads(settings.read_text(encoding="utf-8"))
        data["hooks"]["SessionStart"][0]["hooks"][0]["command"] = "python -m dass_aos refresh"  # older version of ours
        settings.write_text(json.dumps(data), encoding="utf-8")
        ClaudeAdapter(self.root).run()
        self.assertIn(".claude/settings.local.json", (self.root / ".gitignore").read_text(encoding="utf-8"))

    def test_project_mcp_found_whatever_the_key_spelling(self):
        self.home.mkdir()
        key = str(self.root.resolve()).replace("/", "\\").lower()  # Claude Code may store c:\x, C:/x or c:/x
        (self.home / ".claude.json").write_text(json.dumps({"projects": {key: {"mcpServers": {"context7": {}}}}}), encoding="utf-8")
        self.assertIn("user:context7", list(ClaudeAdapter(self.root.resolve()).registered_mcp()))

    def test_user_mcp_detected_or_left_as_convention(self):
        self.home.mkdir()
        (self.home / ".claude.json").write_text(json.dumps({"mcpServers": {"codebase-memory-mcp": {}}}), encoding="utf-8")
        adapter = ClaudeAdapter(self.root)
        adapter.run(yes=True)
        mcp = json.loads((self.root / AOS_DIR_NAME / "native" / "claude-code.json").read_text(encoding="utf-8"))["mcp"]
        self.assertEqual(mcp, {"codebase-memory": "user:codebase-memory-mcp", "context7": "convention"})
        self.assertTrue(any("context7" in w for w in adapter.warnings))

    def test_rtk_pre_tool_use_hook_registered_only_when_installed_not_global_and_enabled(self):
        from dass_aos.native.claude import rewrite_command_for_rtk

        settings_local = self.root / ".claude" / "settings.local.json"
        # 1. Not installed -> no PreToolUse hook
        with mock.patch("dass_aos.memory.check_tool_installed", return_value=None):
            ClaudeAdapter(self.root).run(yes=True)
        data = json.loads(settings_local.read_text(encoding="utf-8"))
        self.assertNotIn("PreToolUse", data.get("hooks", {}))

        # 2. Installed and no global hook -> registers PreToolUse hook idempotently
        with mock.patch("dass_aos.memory.check_tool_installed", return_value="/usr/local/bin/rtk"):
            ClaudeAdapter(self.root).run(yes=True)
            self.assertEqual(ClaudeAdapter(self.root).run(yes=True), [])
        data = json.loads(settings_local.read_text(encoding="utf-8"))
        self.assertIn("PreToolUse", data["hooks"])
        self.assertEqual(len(data["hooks"]["PreToolUse"]), 1)

        # 3. Global hook already present in ~/.claude/settings.json -> skips local PreToolUse hook
        settings_local.unlink()
        global_settings = self.home / ".claude" / "settings.json"
        global_settings.parent.mkdir(parents=True, exist_ok=True)
        global_settings.write_text(
            json.dumps({"hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [{"command": "rtk-hook.sh"}]}]}}),
            encoding="utf-8",
        )
        with mock.patch("dass_aos.memory.check_tool_installed", return_value="/usr/local/bin/rtk"):
            ClaudeAdapter(self.root).run(yes=True)
        data = json.loads(settings_local.read_text(encoding="utf-8"))
        self.assertNotIn("PreToolUse", data.get("hooks", {}))

        # 4. Disabled in .aos/config.json ("rtk": false) -> skips local PreToolUse hook
        global_settings.unlink()
        settings_local.unlink()
        cfg_path = self.root / AOS_DIR_NAME / "config.json"
        cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        cfg["rtk"] = False
        cfg_path.write_text(json.dumps(cfg), encoding="utf-8")
        with mock.patch("dass_aos.memory.check_tool_installed", return_value="/usr/local/bin/rtk"):
            ClaudeAdapter(self.root).run(yes=True)
        data = json.loads(settings_local.read_text(encoding="utf-8"))
        self.assertNotIn("PreToolUse", data.get("hooks", {}))

        # 5. Filter exclusions: noisy commands rewritten, aos/JSON/already-rtk/compound excluded
        self.assertEqual(rewrite_command_for_rtk("git status"), "rtk git status")
        self.assertEqual(rewrite_command_for_rtk("pytest -q"), "rtk pytest -q")
        self.assertIsNone(rewrite_command_for_rtk("rtk git status"))
        self.assertIsNone(rewrite_command_for_rtk("aos verify"))
        self.assertIsNone(rewrite_command_for_rtk("python -m dass_aos doctor"))
        self.assertIsNone(rewrite_command_for_rtk("semgrep --config auto --json"))
        self.assertIsNone(rewrite_command_for_rtk("checkov -d . -o json"))
        self.assertIsNone(rewrite_command_for_rtk("git status --json"))
        self.assertIsNone(rewrite_command_for_rtk("pytest -o json"))
        self.assertIsNone(rewrite_command_for_rtk("git status > out.txt"))
        self.assertIsNone(rewrite_command_for_rtk("pytest 2> err.log"))
        self.assertIsNone(rewrite_command_for_rtk("git apply < patch.diff"))

    def test_stop_gate_hook_is_opt_in_and_respects_retry_cap(self):
        from dass_aos.native.claude import stop_gate_hook

        # Arrange: default config (no stop_gate) -> no Stop hook
        settings_local = self.root / ".claude" / "settings.local.json"
        ClaudeAdapter(self.root).run(yes=True)
        data_default = json.loads(settings_local.read_text(encoding="utf-8"))
        self.assertNotIn("Stop", data_default.get("hooks", {}))

        # Arrange: enable stop_gate
        cfg_path = self.root / AOS_DIR_NAME / "config.json"
        cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        cfg["stop_gate"] = True
        cfg_path.write_text(json.dumps(cfg), encoding="utf-8")

        # Act
        ClaudeAdapter(self.root).run(yes=True)
        data_enabled = json.loads(settings_local.read_text(encoding="utf-8"))

        # Assert: hook registered idempotently
        self.assertIn("Stop", data_enabled.get("hooks", {}))
        self.assertEqual(len(data_enabled["hooks"]["Stop"]), 1)

        # Assert: failing verify exits 2 until retry cap (3), then allows stop (0)
        import io
        from contextlib import redirect_stderr

        from dass_aos.native.manifest import native_source_hash

        err_buf = io.StringIO()
        def _fake_fail(*args, **kwargs):
            print("FAIL: test_boom")
            return 1

        with mock.patch("dass_aos.verifier.run_verification", side_effect=_fake_fail), redirect_stderr(err_buf):
            codes = [stop_gate_hook(self.root, b'{"session_id": "s1"}') for _ in range(4)]
        self.assertEqual(codes, [2, 2, 2, 0])
        self.assertIn("FAIL: test_boom", err_buf.getvalue())

        # Assert: non-dict JSON stdin does not crash
        with mock.patch("dass_aos.verifier.run_verification", return_value=0):
            self.assertEqual(stop_gate_hook(self.root, b'[]'), 0)

        # Assert: toggling stop_gate changes native_source_hash and removes stale Stop hook
        h_enabled = native_source_hash(self.root)
        cfg["stop_gate"] = False
        cfg_path.write_text(json.dumps(cfg), encoding="utf-8")
        h_disabled = native_source_hash(self.root)
        self.assertNotEqual(h_enabled, h_disabled)
        ClaudeAdapter(self.root).run(yes=True)
        data_disabled = json.loads(settings_local.read_text(encoding="utf-8"))
        self.assertEqual(data_disabled.get("hooks", {}).get("Stop", []), [])


class TestAntigravityAdapter(ToolTestCase):
    def test_skills_and_hook_but_no_subagent_files(self):
        AntigravityAdapter(self.root).run(yes=True)
        self.assertTrue((self.root / ".agents" / "skills" / "live-verify" / "SKILL.md").exists())
        self.assertFalse((self.root / ".agents" / "agents").exists())
        self.assertFalse((self.root / ".agents" / "mcp_config.json").exists())

    def test_hook_merges_keeping_foreign_hooks(self):
        hooks = self.root / ".agents" / "hooks.json"
        hooks.parent.mkdir(parents=True)
        hooks.write_text(json.dumps({"lint": {"PostToolUse": []}}), encoding="utf-8")
        AntigravityAdapter(self.root).run(yes=True)
        data = json.loads(hooks.read_text(encoding="utf-8"))
        self.assertIn("lint", data)
        cmd = data["dass-aos-refresh"]["PreInvocation"][0]["command"]
        self.assertIn("refresh --hook antigravity", cmd)
        # Never start with bare `aos refresh`: on Windows cmd.exe resolves bare `aos` to repo-root `aos.py` (VS Code)
        self.assertTrue(cmd.startswith("cd .. && (python -m dass_aos refresh --hook antigravity"))
        self.assertIn("aos.exe refresh --hook antigravity", cmd)
        data["dass-aos-refresh"]["enabled"] = False  # the user turned it off
        hooks.write_text(json.dumps(data), encoding="utf-8")
        AntigravityAdapter(self.root).run(yes=True)
        self.assertFalse(json.loads(hooks.read_text(encoding="utf-8"))["dass-aos-refresh"]["enabled"])

    def test_cleans_files_left_by_the_skill(self):
        # The skill used to write subagents and a project MCP file that Antigravity never loads
        (self.root / ".agents" / "agents").mkdir(parents=True)
        (self.root / ".agents" / "agents" / "reviewer.md").write_text("<!-- DASS-AOS-GENERATED -->\n", encoding="utf-8")
        (self.root / ".agents" / "mcp_config.json").write_text("{}", encoding="utf-8")
        native = self.root / AOS_DIR_NAME / "native"
        native.mkdir(exist_ok=True)
        (native / "antigravity.json").write_text(json.dumps({"files": [".agents/agents/reviewer.md", ".agents/mcp_config.json"]}), encoding="utf-8")
        adapter = AntigravityAdapter(self.root)
        adapter.run(yes=True)
        self.assertFalse((self.root / ".agents" / "agents" / "reviewer.md").exists())
        # JSON has no marker: it may hold the user's keys, so it is reported, never deleted
        self.assertTrue((self.root / ".agents" / "mcp_config.json").exists())
        self.assertTrue(any("mcp_config.json" in w for w in adapter.warnings))

    def test_managed_block_delegation_lists_read_only_roles(self):
        block = build_managed_block("GEMINI.md", self.root)
        line = next(x for x in block.splitlines() if "enable_write_tools" in x)
        for role in ("reviewer", "adversarial-verifier", "security-auditor"):
            self.assertIn(f"`{role}`", line)
        self.assertNotIn("`app-builder`", line)
        self.assertNotIn("define_subagent", build_managed_block("CLAUDE.md", self.root))


class TestAntigravityRefreshHook(ToolTestCase):
    @staticmethod
    def payload(conversation):
        return json.dumps({"conversationId": conversation, "workspacePaths": ["C:/Users/José/proyecto"]}, ensure_ascii=False).encode("utf-8")

    def test_injects_once_per_conversation(self):
        first = json.loads(refresh_hook(self.root, self.payload("c1")))
        self.assertIn("Refresco", first["injectSteps"][0]["ephemeralMessage"])
        self.assertEqual(refresh_hook(self.root, self.payload("c1")), "{}")
        self.assertIn("injectSteps", refresh_hook(self.root, self.payload("c2")))

    def test_bom_from_the_shell_is_accepted(self):
        self.assertIn("injectSteps", refresh_hook(self.root, "﻿".encode("utf-8") + self.payload("c3")))

    def test_invalid_stdin_never_fails(self):
        self.assertEqual(refresh_hook(self.root, b"no es json"), "{}")
        self.assertEqual(refresh_hook(self.root, b""), "{}")


if __name__ == "__main__":
    unittest.main()
