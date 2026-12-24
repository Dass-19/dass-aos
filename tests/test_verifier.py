"""Tests for isolated phase verification (`aos verify --tests / --changed`)."""
from __future__ import annotations

import io
import json
import shutil
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from dass_aos.cli import main as cli_main
from dass_aos.verifier import build_scoped_test_command, find_related_tests, run_verification


class TestScopedVerification(unittest.TestCase):
    def setUp(self):
        self.temp_dir = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_build_scoped_command_for_unittest_converts_file_paths(self):
        # Arrange
        base = 'python -m unittest discover -b -s tests -p "test_*.py"'

        # Act
        cmd, skip = build_scoped_test_command(
            self.temp_dir, base, tests="tests/test_risk.py tests/test_plans.py", changed_only=False
        )

        # Assert
        self.assertIsNone(skip)
        self.assertEqual(cmd, "python -m unittest tests.test_risk tests.test_plans")

    def test_build_scoped_command_for_pytest_and_npm(self):
        # Arrange
        pytest_base = "pytest"
        npm_base = "npm test"

        # Act
        pytest_cmd, pytest_skip = build_scoped_test_command(
            self.temp_dir, pytest_base, tests="tests/test_api.py", changed_only=False
        )
        npm_cmd, npm_skip = build_scoped_test_command(
            self.temp_dir, npm_base, tests="src/auth.test.ts", changed_only=False
        )

        # Assert
        self.assertIsNone(pytest_skip)
        self.assertEqual(pytest_cmd, "pytest tests/test_api.py")
        self.assertIsNone(npm_skip)
        self.assertEqual(npm_cmd, "npm test -- src/auth.test.ts")

    def test_build_scoped_command_for_go_and_cargo(self):
        # Arrange / Act
        go_cmd, go_skip = build_scoped_test_command(
            self.temp_dir, "go test ./...", tests="./internal/auth/...", changed_only=False
        )
        cargo_cmd, cargo_skip = build_scoped_test_command(
            self.temp_dir, "cargo test", tests="auth::login", changed_only=False
        )

        # Assert
        self.assertIsNone(go_skip)
        self.assertEqual(go_cmd, "go test ./internal/auth/...")
        self.assertIsNone(cargo_skip)
        self.assertEqual(cargo_cmd, "cargo test auth::login")

    def test_find_related_tests_maps_source_and_direct_test_files(self):
        # Arrange
        (self.temp_dir / "dass_aos").mkdir()
        (self.temp_dir / "tests").mkdir()
        (self.temp_dir / "dass_aos" / "verifier.py").write_text("", encoding="utf-8")
        (self.temp_dir / "tests" / "test_verifier.py").write_text("", encoding="utf-8")
        (self.temp_dir / "tests" / "test_extra.py").write_text("", encoding="utf-8")
        (self.temp_dir / "README.md").write_text("", encoding="utf-8")

        # Act
        related = find_related_tests(
            self.temp_dir,
            ["dass_aos/verifier.py", "tests/test_extra.py", "README.md"],
        )

        # Assert
        self.assertEqual(related, ["tests/test_verifier.py", "tests/test_extra.py"])

    def test_changed_only_without_matching_tests_skips_instead_of_running_full_suite(self):
        # Arrange
        (self.temp_dir / ".aos").mkdir()
        (self.temp_dir / ".aos" / "config.json").write_text(
            json.dumps({"lint_command": None, "test_command": "python -m unittest discover -s tests"}),
            encoding="utf-8",
        )
        buf = io.StringIO()

        # Act
        with mock.patch("dass_aos.verifier._git_changed_relpaths", return_value=["README.md"]), \
             mock.patch("dass_aos.verifier.subprocess.run") as run_mock, \
             redirect_stdout(buf):
            rc = run_verification(self.temp_dir, check_type="test", changed_only=True)

        # Assert
        self.assertEqual(rc, 0)
        run_mock.assert_not_called()
        self.assertIn("SKIPPED", buf.getvalue())
        self.assertIn("sin tests relacionados", buf.getvalue())

    def test_cli_verify_accepts_tests_and_changed_flags(self):
        # Arrange
        buf = io.StringIO()

        # Act
        with mock.patch("dass_aos.cli.run_verification", return_value=0) as verify_mock, \
             redirect_stdout(buf):
            rc1 = cli_main(["verify", "--project-root", str(self.temp_dir), "--tests", "tests/test_risk.py"])
            rc2 = cli_main(["verify", "--project-root", str(self.temp_dir), "--changed"])

        # Assert
        self.assertEqual((rc1, rc2), (0, 0))
        self.assertEqual(verify_mock.call_args_list[0].kwargs["tests"], "tests/test_risk.py")
        self.assertFalse(verify_mock.call_args_list[0].kwargs["changed_only"])
        self.assertIsNone(verify_mock.call_args_list[1].kwargs["tests"])
        self.assertTrue(verify_mock.call_args_list[1].kwargs["changed_only"])

    def test_full_verification_without_flags_preserves_default_behavior(self):
        # Arrange
        (self.temp_dir / ".aos").mkdir()
        (self.temp_dir / ".aos" / "config.json").write_text(
            json.dumps({"lint_command": None, "test_command": "python -m unittest discover -s tests"}),
            encoding="utf-8",
        )
        buf = io.StringIO()

        # Act
        with mock.patch("dass_aos.verifier.subprocess.run", return_value=mock.Mock(returncode=0)) as run_mock, \
             redirect_stdout(buf):
            rc = run_verification(self.temp_dir, check_type="test")

        # Assert
        self.assertEqual(rc, 0)
        run_mock.assert_called_once()
        self.assertEqual(run_mock.call_args.args[0], "python -m unittest discover -s tests")

    def test_scoped_unittest_normalizes_dot_slash_spaces_and_uses_shell_false(self):
        from dass_aos.verifier import build_scoped_test_argv

        # Arrange
        base = "python -m unittest discover -s tests"
        (self.temp_dir / ".aos").mkdir()
        (self.temp_dir / ".aos" / "config.json").write_bytes(
            json.dumps({"lint_command": None, "test_command": base}).encode("utf-8-sig")
        )

        # Act
        argv_dot, skip_dot = build_scoped_test_argv(self.temp_dir, base, tests="./tests/test_risk.py")
        argv_space, skip_space = build_scoped_test_argv(self.temp_dir, base, tests='"tests/my dir/test_a.py"')
        argv_go, skip_go = build_scoped_test_argv(
            self.temp_dir, "go test ./...", tests="internal/auth/service_test.go"
        )
        with mock.patch("dass_aos.verifier.subprocess.run", return_value=mock.Mock(returncode=0)) as run_mock:
            rc = run_verification(self.temp_dir, check_type="test", tests="./tests/test_risk.py", compact=True)

        # Assert
        self.assertIsNone(skip_dot)
        self.assertEqual(argv_dot, ["python", "-m", "unittest", "tests.test_risk"])
        self.assertIsNone(skip_space)
        self.assertEqual(argv_space, ["python", "-m", "unittest", "tests.my dir.test_a"])
        self.assertIsNone(skip_go)
        self.assertEqual(argv_go, ["go", "test", "./internal/auth"])
        self.assertEqual(rc, 0)
        self.assertIs(run_mock.call_args.kwargs["shell"], False)
        self.assertEqual(run_mock.call_args.kwargs["encoding"], "utf-8")
        self.assertEqual(run_mock.call_args.kwargs["errors"], "replace")


if __name__ == "__main__":
    unittest.main()
