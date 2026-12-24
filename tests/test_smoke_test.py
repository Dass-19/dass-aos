"""Tests for contract-driven `run_smoke_test.py` (AAA + ephemeral local HTTP server)."""
from __future__ import annotations

import importlib.util
import json
import shutil
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

RUNNER_PATH = (
    Path(__file__).resolve().parent.parent
    / "dass_aos"
    / "templates"
    / "skills"
    / "bin"
    / "run_smoke_test.py"
)


def _load_runner():
    spec = importlib.util.spec_from_file_location("aos_run_smoke_test", RUNNER_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _make_handler():
    store = {}
    seq = {"n": 0}

    class _Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):  # noqa: A002
            pass

        def _send_json(self, status: int, payload: dict, extra_headers: dict | None = None):
            raw = json.dumps(payload).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            if extra_headers:
                for k, v in extra_headers.items():
                    self.send_header(k, v)
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):
            if self.path == "/health":
                return self._send_json(200, {"status": "ok"})
            if self.path == "/api/items/missing":
                return self._send_json(404, {"error": "not_found"})
            if self.path.startswith("/api/items/"):
                item_id = self.path.rsplit("/", 1)[-1]
                if item_id in store:
                    return self._send_json(200, store[item_id])
                return self._send_json(404, {"error": "not_found"})
            if self.path == "/api/secret":
                if self.headers.get("Authorization") != "Bearer test-ok":
                    return self._send_json(401, {"error": "unauthorized"})
                return self._send_json(200, {"ok": True}, extra_headers={"Set-Cookie": "sid=super-secret-value"})
            return self._send_json(404, {"error": "unknown"})

        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length).decode("utf-8") if length else "{}"
            data = json.loads(raw) if raw else {}
            if self.path == "/api/items":
                name = data.get("name")
                if not isinstance(name, str) or not name.strip():
                    return self._send_json(422, {"error": "name required"})
                seq["n"] += 1
                item_id = str(seq["n"])
                item = {"id": item_id, "name": name.strip(), "active": True}
                store[item_id] = item
                return self._send_json(201, item)
            return self._send_json(404, {"error": "unknown"})

    return _Handler


class TestRunSmokeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.runner = _load_runner()
        cls.server = HTTPServer(("127.0.0.1", 0), _make_handler())
        cls.base_url = f"http://127.0.0.1:{cls.server.server_address[1]}"
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        self.temp_dir = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_legacy_health_check_without_contract_passes(self):
        # Arrange / Act
        report = self.runner.run_suite(self.base_url, contract_path=None)

        # Assert
        self.assertEqual(report["summary"]["passed"], 1)
        self.assertEqual(report["summary"]["failed"], 0)

    def test_contract_scenarios_validate_status_types_business_and_read_after_write(self):
        # Arrange
        contract = self.temp_dir / "items.scenarios.json"
        contract.write_text(
            json.dumps({
                "cases": [
                    {
                        "name": "create_and_read_item",
                        "kind": "happy",
                        "method": "POST",
                        "path": "/api/items",
                        "body": {"name": "café"},
                        "expect_status": 201,
                        "required_fields": ["id", "name", "active"],
                        "field_types": {"id": "str", "name": "str", "active": "bool"},
                        "expect_equals": {"name": "café", "active": True},
                        "read_after_write": {
                            "path": "/api/items/{id}",
                            "expect_status": 200,
                            "expect_equals": {"name": "café"},
                        },
                    },
                    {
                        "name": "reject_blank_name",
                        "kind": "validation_error",
                        "method": "POST",
                        "path": "/api/items",
                        "body": {"name": "   "},
                        "expect_status": [400, 422],
                        "required_fields": ["error"],
                    },
                    {
                        "name": "missing_item_returns_404",
                        "kind": "not_found",
                        "method": "GET",
                        "path": "/api/items/missing",
                        "expect_status": 404,
                    },
                    {
                        "name": "secret_requires_auth",
                        "kind": "unauthorized",
                        "method": "GET",
                        "path": "/api/secret",
                        "expect_status": 401,
                    },
                    {
                        "name": "secret_sets_cookie_header_redacted",
                        "kind": "happy",
                        "method": "GET",
                        "path": "/api/secret",
                        "headers": {"Authorization": "Bearer test-ok"},
                        "expect_status": 200,
                        "expect_headers": {"set-cookie": "*"},
                    },
                ]
            }),
            encoding="utf-8",
        )

        # Act
        report = self.runner.run_suite(self.base_url, contract_path=str(contract))
        serialized = json.dumps(report)

        # Assert
        self.assertEqual(report["summary"]["passed"], 5)
        self.assertEqual(report["summary"]["failed"], 0)
        self.assertNotIn("super-secret-value", serialized)
        self.assertNotIn("test-ok", serialized)

    def test_contract_failure_detects_wrong_field_type_and_missing_field(self):
        # Arrange
        contract = self.temp_dir / "bad.scenarios.json"
        contract.write_text(
            json.dumps({
                "cases": [
                    {
                        "name": "wrong_schema",
                        "method": "GET",
                        "path": "/health",
                        "expect_status": 200,
                        "required_fields": ["status", "missing_field"],
                        "field_types": {"status": "int"},
                    }
                ]
            }),
            encoding="utf-8",
        )

        # Act
        report = self.runner.run_suite(self.base_url, contract_path=str(contract))

        # Assert
        self.assertEqual(report["summary"]["failed"], 1)
        errors = " | ".join(report["results"][0]["errors"])
        self.assertIn("missing_field", errors)
        self.assertIn("status", errors)

    def test_invalid_contract_json_fails_cleanly(self):
        # Arrange
        contract = self.temp_dir / "broken.json"
        contract.write_text("{not json", encoding="utf-8")

        # Act
        report = self.runner.run_suite(self.base_url, contract_path=str(contract))

        # Assert
        self.assertEqual(report["summary"]["failed"], 1)
        self.assertIn("error", report["results"][0]["status"])

    def test_redaction_and_strict_status_bool_and_url_encoding(self):
        # Arrange
        contract = self.temp_dir / "strict.scenarios.json"
        contract.write_text(
            json.dumps({
                "cases": [
                    {
                        "name": "redacted_header_mismatch",
                        "method": "GET",
                        "path": "/api/secret",
                        "headers": {"Authorization": "Bearer test-ok"},
                        "expect_status": 200,
                        "expect_headers": {"set-cookie": "expected-secret-token"},
                    },
                    {
                        "name": "empty_expect_status_fails",
                        "method": "GET",
                        "path": "/health",
                        "expect_status": [],
                    },
                    {
                        "name": "string_expect_status_fails",
                        "method": "GET",
                        "path": "/health",
                        "expect_status": "200",
                    },
                    {
                        "name": "bool_does_not_equal_int",
                        "method": "POST",
                        "path": "/api/items",
                        "body": {"name": "boolcheck"},
                        "expect_status": 201,
                        "expect_equals": {"active": 1},
                    },
                ]
            }),
            encoding="utf-8",
        )

        # Act
        report = self.runner.run_suite(self.base_url, contract_path=str(contract))
        serialized = json.dumps(report)

        # Assert
        self.assertEqual(report["summary"]["failed"], 4)
        self.assertIn("<redacted>", " ".join(report["results"][0]["errors"]))
        self.assertNotIn("super-secret-value", serialized)
        self.assertNotIn("expected-secret-token", serialized)
        self.assertIn("expect_status", " ".join(report["results"][1]["errors"]))
        self.assertIn("expect_status", " ".join(report["results"][2]["errors"]))

        # Act: read_after_write encodes special characters in {id}
        encoded_case = {
            "name": "raw_encoding",
            "method": "GET",
            "path": "/health",
            "expect_status": 200,
            "read_after_write": {"path": "/api/items/{id}", "id_field": "status", "expect_status": 404},
        }
        raw_res = self.runner._run_case(self.base_url, encoded_case, timeout=5.0)
        self.assertEqual(raw_res["status"], "passed")
        # Direct check that urllib.parse.quote handles spaces/query chars
        err_res = self.runner._validate_response(
            {"read_after_write": {"path": "/api/items/{id}"}},
            200,
            {},
            json.dumps({"id": "a b?x=1"}),
        )
        self.assertEqual(err_res[0], [])


if __name__ == "__main__":
    unittest.main()
