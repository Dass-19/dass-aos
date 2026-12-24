"""Tests for the pre-commit guard (deny_paths) in .aos/hooks/pre_commit.py."""
import importlib.util
import shutil
import unittest
from pathlib import Path

from dass_aos.constants import DEFAULT_DENY_PATHS

HOOK = Path(__file__).resolve().parent.parent / "dass_aos" / "templates" / "hooks" / "pre_commit.py"


def load_hook():
    spec = importlib.util.spec_from_file_location("aos_pre_commit", HOOK)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TestPreCommitGuard(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.hook = load_hook()

    def test_commit_runs_lint_only_and_push_runs_full_verify(self):
        from unittest import mock

        calls = []
        with mock.patch.object(self.hook, "staged_files", return_value=[]), \
                mock.patch.object(self.hook.subprocess, "run", side_effect=lambda cmd, **kw: (calls.append(cmd[3:]), mock.Mock(returncode=0))[1]):
            self.assertEqual(self.hook.main([]), 0)
            self.assertEqual(self.hook.main(["--push"]), 0)
        self.assertEqual(calls, [["verify", "--type", "lint"], ["verify"]])

    def test_env_and_credentials_are_blocked(self):
        for path in [".env", "config/.env", ".env.production", "certs/server.pem", "keys/id_rsa", ".ssh/config"]:
            self.assertTrue(self.hook.blocked([path], DEFAULT_DENY_PATHS), path)

    def test_ssh_directory_matches_nested_paths(self):
        self.assertTrue(self.hook.blocked(["home/user/.ssh/config"], [".ssh/"]))
        self.assertEqual(self.hook.blocked(["src/.envrc"], [".env"]), [])

    def test_regular_source_files_are_not_blocked(self):
        self.assertEqual(self.hook.blocked(["src/app.py", "README.md", "docs/env.md"], DEFAULT_DENY_PATHS), [])

    def test_exceptions_unblock_example_files(self):
        self.assertEqual(self.hook.blocked(["backend/env/.env.example"], DEFAULT_DENY_PATHS), [])
        self.assertTrue(self.hook.blocked(["backend/env/dev/.env"], DEFAULT_DENY_PATHS))
        patterns = ["*.env", "!*.example.env"]
        self.assertEqual(self.hook.blocked(["deploy/env/build.example.env"], patterns), [])
        self.assertTrue(self.hook.blocked(["deploy/env/prod.env"], patterns))

    def test_allowlist_is_empty_by_default(self):
        import os
        import tempfile

        previous = os.getcwd()
        empty = Path(tempfile.mkdtemp())
        os.chdir(empty)
        try:
            self.assertEqual(self.hook.deny_paths(), [])
        finally:
            os.chdir(previous)
            shutil.rmtree(empty, ignore_errors=True)

    def test_protected_paths_warns_by_default_and_blocks_in_block_mode(self):
        import io
        import json
        import os
        import tempfile
        from contextlib import redirect_stderr
        from unittest import mock

        # Arrange
        prev = os.getcwd()
        repo = Path(tempfile.mkdtemp())
        (repo / ".aos").mkdir()
        os.chdir(repo)
        try:
            # warn mode (default)
            (repo / ".aos" / "config.json").write_text(
                json.dumps({"deny_paths": [], "protected_paths": [".aos/contracts/", "tests/acceptance/"]}),
                encoding="utf-8",
            )
            err_warn = io.StringIO()
            with mock.patch.object(self.hook, "staged_files", return_value=[".aos/contracts/http/users.yaml"]), \
                 mock.patch.object(self.hook, "run_verify", return_value=0), \
                 redirect_stderr(err_warn):
                rc_warn = self.hook.main([])

            # block mode (opt-in)
            (repo / ".aos" / "config.json").write_text(
                json.dumps({
                    "deny_paths": [],
                    "protected_paths": [".aos/contracts/"],
                    "protected_paths_mode": "block",
                }),
                encoding="utf-8",
            )
            err_block = io.StringIO()
            with mock.patch.object(self.hook, "staged_files", return_value=[".aos/contracts/http/users.yaml"]), \
                 mock.patch.object(self.hook, "run_verify", return_value=0), \
                 redirect_stderr(err_block):
                rc_block = self.hook.main([])
        finally:
            os.chdir(prev)
            shutil.rmtree(repo, ignore_errors=True)

        # Assert
        self.assertEqual(rc_warn, 0)
        self.assertIn("protected_paths", err_warn.getvalue())
        self.assertEqual(rc_block, 1)
        self.assertIn("protected_paths", err_block.getvalue())

    def test_staged_files_uses_quotepath_false_and_nul_delimiter(self):
        from unittest import mock

        # Arrange
        fake = mock.Mock(returncode=0, stdout="clavesá.pem\0.SSH/id_rsa\0")

        # Act
        with mock.patch.object(self.hook.subprocess, "run", return_value=fake) as run_mock:
            files = self.hook.staged_files()

        # Assert
        self.assertEqual(files, ["clavesá.pem", ".SSH/id_rsa"])
        cmd = run_mock.call_args.args[0]
        self.assertIn("core.quotepath=false", cmd)
        self.assertIn("-z", cmd)


if __name__ == "__main__":
    unittest.main()
