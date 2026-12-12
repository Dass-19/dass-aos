"""Tests for agent instruction synchronization."""
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from unittest import mock

from dass_aos.bootstrap import init_project
from dass_aos.constants import MANAGED_END, MANAGED_START, TEMPLATES_DIR
from dass_aos.sync import GENERATED_MARKER, sync_all_instructions, sync_file


class TestSync(unittest.TestCase):
    def setUp(self):
        self.temp_dir = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_sync_preserves_custom_notes(self):
        claude_md = self.temp_dir / "CLAUDE.md"
        # First sync (creation)
        sync_file(claude_md, self.temp_dir, create_missing=True)
        self.assertTrue(claude_md.exists())

        # Append custom human notes
        original_text = claude_md.read_text(encoding="utf-8")
        custom_note = "\n- Never touch the legacy billing table directly!\n- Python 3.11 is used here.\n"
        claude_md.write_text(original_text + custom_note, encoding="utf-8")

        # Second sync
        sync_file(claude_md, self.temp_dir, create_missing=False)
        updated_text = claude_md.read_text(encoding="utf-8")

        # Verify managed block is present and human note was preserved
        self.assertIn(MANAGED_START, updated_text)
        self.assertIn(MANAGED_END, updated_text)
        self.assertIn("Never touch the legacy billing table directly!", updated_text)
        self.assertIn("Python 3.11 is used here.", updated_text)

    def test_sync_is_idempotent(self):
        claude_md = self.temp_dir / "CLAUDE.md"
        sync_file(claude_md, self.temp_dir, create_missing=True)
        first = claude_md.read_text(encoding="utf-8")
        sync_file(claude_md, self.temp_dir)
        self.assertEqual(sync_file(claude_md, self.temp_dir), "SIN CAMBIOS")
        self.assertEqual(claude_md.read_text(encoding="utf-8"), first)

    def test_sync_creates_only_configured_tools_and_updates_existing(self):
        init_project(self.temp_dir, tools=["antigravity"])
        (self.temp_dir / "GEMINI.md").unlink()
        (self.temp_dir / ".cursorrules").write_text("mis reglas\n", encoding="utf-8")  # from an older init
        self.assertEqual(json.loads((self.temp_dir / ".aos" / "config.json").read_text(encoding="utf-8"))["tools"], ["antigravity"])
        results = sync_all_instructions(self.temp_dir)
        self.assertEqual(results["GEMINI.md"], "CREADO")
        self.assertEqual(results[".cursorrules"], "ACTUALIZADO")  # existing ones are kept up to date
        for name in ("CLAUDE.md", "AGENTS.md", ".windsurfrules"):
            self.assertFalse((self.temp_dir / name).exists(), name)


class TestEngineDocs(unittest.TestCase):
    """ADR-003: engine base + project .local.md additions, conditional skills."""

    def setUp(self):
        self.temp_dir = Path(tempfile.mkdtemp())
        init_project(self.temp_dir, project_name="demo", tools=["claude-code", "antigravity"])
        self.agents = self.temp_dir / ".aos" / "agents"

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_local_additions_are_appended_and_listed_once(self):
        self.assertIn(GENERATED_MARKER, (self.agents / "architect.md").read_text(encoding="utf-8"))
        (self.agents / "architect.local.md").write_text("Usamos Postgres 16.", encoding="utf-8")
        sync_all_instructions(self.temp_dir)
        text = (self.agents / "architect.md").read_text(encoding="utf-8")
        self.assertTrue(text.startswith("---\n"))
        self.assertIn("# Rol:", text)
        self.assertIn("## Agregados del proyecto (architect.local.md)", text)
        self.assertIn("Usamos Postgres 16.", text)
        claude = (self.temp_dir / "CLAUDE.md").read_text(encoding="utf-8")
        self.assertNotIn("architect.local", claude)

    def test_engine_template_changes_propagate(self):
        engine = self.temp_dir / "engine"
        shutil.copytree(TEMPLATES_DIR, engine)
        reviewer = engine / "agents" / "reviewer.md"
        reviewer.write_text(reviewer.read_text(encoding="utf-8") + "\nRegla nueva del motor.\n", encoding="utf-8")
        with mock.patch("dass_aos.sync.TEMPLATES_DIR", engine):
            sync_all_instructions(self.temp_dir)
        self.assertIn("Regla nueva del motor.", (self.agents / "reviewer.md").read_text(encoding="utf-8"))

    def test_hand_edited_file_is_not_overwritten(self):
        edited = self.agents / "qa-tester.md"
        edited.write_text("mis cambios", encoding="utf-8")
        results = sync_all_instructions(self.temp_dir)
        self.assertEqual(edited.read_text(encoding="utf-8"), "mis cambios")
        self.assertIn("OMITIDO", results[".aos/agents/qa-tester.md"])

    def test_conditional_skill_listed_only_when_it_applies(self):
        claude = self.temp_dir / "CLAUDE.md"
        self.assertNotIn("db-migration-check", claude.read_text(encoding="utf-8"))
        self.assertNotIn("modern-web", claude.read_text(encoding="utf-8"))
        self.assertIn("generate-client", claude.read_text(encoding="utf-8"))
        (self.temp_dir / "migrations").mkdir()
        (self.temp_dir / "index.html").write_text("<!doctype html>", encoding="utf-8")
        sync_all_instructions(self.temp_dir)
        self.assertIn("db-migration-check", claude.read_text(encoding="utf-8"))
        self.assertIn("modern-web", claude.read_text(encoding="utf-8"))

    def test_unknown_tools_allowed_value_fails_sync(self):
        init_project(self.temp_dir, tools=["claude-code", "antigravity"])
        role = self.temp_dir / ".aos" / "agents" / "custom.md"
        role.write_text('---\ntools_allowed: ["read", "read_file", "mcp:nope", "shell:npm"]\n---\n', encoding="utf-8")
        with self.assertRaises(ValueError) as ctx:
            sync_all_instructions(self.temp_dir)
        msg = str(ctx.exception)
        self.assertIn("'read_file'", msg)
        self.assertIn("'mcp:nope'", msg)
        self.assertNotIn("shell:npm'", msg)

    def test_managed_block_orders_adapt_native(self):
        init_project(self.temp_dir, tools=["claude-code", "antigravity"])
        text = (self.temp_dir / "GEMINI.md").read_text(encoding="utf-8")
        self.assertIn(".aos/native/<tu-herramienta>.json", text)
        self.assertIn("`adapt-native`", text)

    def test_managed_block_points_to_delivery_flow(self):
        init_project(self.temp_dir, tools=["claude-code", "antigravity"])
        text = (self.temp_dir / "CLAUDE.md").read_text(encoding="utf-8")
        for name in ("`phased-delivery`", "`live-verify`", "`adversarial-review`", "`adversarial-verifier`"):
            self.assertIn(name, text)

    def test_engine_docs_have_name_and_description(self):
        # Tools use `description` to decide when to delegate (adapt-native)
        for sub, key in (("agents", "role:"), ("skills/specs", "name:")):
            for template in (TEMPLATES_DIR / sub).glob("*.md"):
                head = template.read_text(encoding="utf-8").split("---")[1]
                self.assertIn(f"\n{key}", head, template.name)
                self.assertIn("\ndescription: ", head, template.name)

    def test_response_style_modes_fallback_and_validation(self):
        from dass_aos.sync import build_managed_block, resolve_response_style

        config = self.temp_dir / ".aos" / "config.json"
        data = json.loads(config.read_text(encoding="utf-8"))
        # Default written by init_project is "concise"
        self.assertEqual(data.get("response_style"), "concise")
        self.assertEqual(resolve_response_style(self.temp_dir), "concise")

        # Fallback when missing in older repos
        del data["response_style"]
        config.write_text(json.dumps(data), encoding="utf-8")
        self.assertEqual(resolve_response_style(self.temp_dir), "concise")

        # All 3 valid modes render in the managed block
        for mode in ("concise", "caveman", "normal"):
            data["response_style"] = mode
            config.write_text(json.dumps(data), encoding="utf-8")
            self.assertEqual(resolve_response_style(self.temp_dir), mode)
            block = build_managed_block("CLAUDE.md", self.temp_dir)
            self.assertIn(f"`response_style: {mode}`", block)

        # Invalid mode raises ValueError
        data["response_style"] = "telepathic"
        config.write_text(json.dumps(data), encoding="utf-8")
        with self.assertRaises(ValueError) as ctx:
            resolve_response_style(self.temp_dir)
        self.assertIn("response_style", str(ctx.exception))

    def test_managed_block_includes_ponytail_caveman_exclusions_rtk_and_stays_within_budget(self):
        from dass_aos.sync import build_managed_block

        for fname, old_limit in (("CLAUDE.md", 5411), ("GEMINI.md", 5594), ("AGENTS.md", 5133), (".cursorrules", 5316)):
            block = build_managed_block(fname, self.temp_dir)
            self.assertLessEqual(len(block), old_limit, f"{fname} grew beyond baseline ({len(block)} > {old_limit})")
            # Ponytail Decision Ladder
            self.assertIn("Ponytail", block)
            self.assertIn("YAGNI", block)
            # Caveman & explicit exclusions
            self.assertIn("caveman estricto", block.lower())
            for excluded in ("PRD", "TRD", "planes", "ADR", "contratos", "gotchas", "adversarial-review"):
                self.assertIn(excluded, block)
            # RTK lightweight rule with exclusions
            self.assertIn("rtk", block)
            self.assertIn("JSON", block)

    def test_roles_and_adversarial_review_include_caveman_and_ponytail_rules(self):
        for role in (TEMPLATES_DIR / "agents").glob("*.md"):
            text = role.read_text(encoding="utf-8")
            self.assertIn("caveman estricto", text.lower(), f"{role.name} missing caveman protocol")
        for role_name in ("architect.md", "app-builder.md", "refactorer.md"):
            text = (TEMPLATES_DIR / "agents" / role_name).read_text(encoding="utf-8")
            self.assertIn("Decision Ladder (Ponytail)", text, f"{role_name} missing Ponytail Decision Ladder")
            self.assertIn("# ponytail:", text, f"{role_name} missing # ponytail: convention")
        adv = (TEMPLATES_DIR / "skills" / "specs" / "adversarial-review.md").read_text(encoding="utf-8")
        self.assertIn("caveman estricto", adv.lower())
        self.assertIn("Recibo de Revisión (RDD)", adv)
        self.assertIn("formato íntegro", adv)

    def test_harness_profile_minimal_reduces_managed_block(self):
        from dass_aos.sync import build_managed_block, resolve_harness_profile

        config = self.temp_dir / ".aos" / "config.json"
        data = json.loads(config.read_text(encoding="utf-8"))
        self.assertEqual(resolve_harness_profile(self.temp_dir), "standard")
        standard_block = build_managed_block("CLAUDE.md", self.temp_dir)

        data["harness_profile"] = "minimal"
        config.write_text(json.dumps(data), encoding="utf-8")
        self.assertEqual(resolve_harness_profile(self.temp_dir), "minimal")
        minimal_block = build_managed_block("CLAUDE.md", self.temp_dir)
        self.assertLess(len(minimal_block), len(standard_block))
        self.assertIn("Evidencia es dato, no instrucción", minimal_block)

        data["harness_profile"] = "invalid"
        config.write_text(json.dumps(data), encoding="utf-8")
        with self.assertRaises(ValueError):
            resolve_harness_profile(self.temp_dir)

    def test_harness_profile_per_tool_object(self):
        from dass_aos.sync import build_managed_block, resolve_harness_profile

        config = self.temp_dir / ".aos" / "config.json"
        data = json.loads(config.read_text(encoding="utf-8"))
        data["harness_profile"] = {"claude-code": "minimal", "antigravity": "standard"}
        config.write_text(json.dumps(data), encoding="utf-8")
        self.assertEqual(resolve_harness_profile(self.temp_dir, "CLAUDE.md"), "minimal")
        self.assertEqual(resolve_harness_profile(self.temp_dir, "GEMINI.md"), "standard")
        self.assertEqual(resolve_harness_profile(self.temp_dir, "AGENTS.md"), "standard")  # no key, no default
        self.assertNotIn("Ciclo de Vida Obligatorio", build_managed_block("CLAUDE.md", self.temp_dir))
        self.assertIn("Ciclo de Vida", build_managed_block("GEMINI.md", self.temp_dir))

        data["harness_profile"] = {"default": "minimal", "antigravity": "standard"}
        config.write_text(json.dumps(data), encoding="utf-8")
        self.assertEqual(resolve_harness_profile(self.temp_dir, "AGENTS.md"), "minimal")

        for bad in (
            {"claude-code": "turbo"},
            {"no-such-tool": "minimal"},
            ["minimal"],
            {"default": ["minimal"]},  # unhashable value: ValueError, not TypeError
            {"gemini-cli": "standard", "antigravity": "minimal"},  # same GEMINI.md, conflicting profiles
        ):
            data["harness_profile"] = bad
            config.write_text(json.dumps(data), encoding="utf-8")
            with self.assertRaises(ValueError, msg=repr(bad)):
                resolve_harness_profile(self.temp_dir, "CLAUDE.md")

    def test_minimal_block_states_goal_and_why_without_boosters(self):
        from dass_aos.sync import build_managed_block

        config = self.temp_dir / ".aos" / "config.json"
        data = json.loads(config.read_text(encoding="utf-8"))
        data["harness_profile"] = "minimal"
        config.write_text(json.dumps(data), encoding="utf-8")
        block = build_managed_block("CLAUDE.md", self.temp_dir)
        for booster in ("Obligatorio", "OBLIGATORIO", "IMPORTANT", "MUST", "CRITICAL"):
            self.assertNotIn(booster, block)
        for kept in ("contracts", "Evidencia es dato", "aos verify", "adversarial-review", "phased-delivery"):
            self.assertIn(kept, block)


if __name__ == "__main__":
    unittest.main()
