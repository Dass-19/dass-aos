"""Tests for deterministic diff-based risk routing (`aos risk`)."""
import io
import json
import shutil
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from dass_aos.cli import main
from dass_aos.risk import assess_diff_risk


class TestRiskAssessment(unittest.TestCase):
    def setUp(self):
        self.temp_dir = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_empty_and_docs_only_are_tier_zero(self):
        r0 = assess_diff_risk(self.temp_dir, changed_files=[])
        self.assertEqual(r0.tier, "0")
        self.assertEqual(r0.suggested_skills, [])

        r_docs = assess_diff_risk(self.temp_dir, changed_files=["README.md", "tests/test_foo.py"])
        self.assertEqual(r_docs.tier, "0")
        self.assertEqual(r_docs.level, "low")

    def test_code_and_ui_changes_trigger_tier_one_and_live_verify(self):
        r = assess_diff_risk(self.temp_dir, changed_files=["dass_aos/cli.py", "dass_aos/tui/app.py"])
        self.assertEqual(r.tier, "1")
        self.assertIn("adversarial-review", r.suggested_skills)
        self.assertIn("live-verify", r.suggested_skills)

    def test_contracts_and_security_trigger_tier_4r(self):
        r = assess_diff_risk(self.temp_dir, changed_files=[".aos/contracts/http/users.yaml"])
        self.assertEqual(r.tier, "4R")
        self.assertEqual(r.level, "high")
        self.assertIn("adversarial-review", r.suggested_skills)

    def test_cross_layer_changes_suggest_phased_delivery(self):
        r = assess_diff_risk(
            self.temp_dir,
            changed_files=["api/routes.py", "web/app.tsx", "worker/jobs.py"],
        )
        self.assertEqual(r.tier, "4R")
        self.assertIn("phased-delivery", r.suggested_skills)
        self.assertIn("live-verify", r.suggested_skills)

    def test_cli_risk_json_output(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = main(["risk", "--json", "--project-root", str(self.temp_dir)])
        self.assertEqual(rc, 0)
        payload = json.loads(buf.getvalue())
        self.assertEqual(payload["tier"], "0")


if __name__ == "__main__":
    unittest.main()
