"""Tests for DeepSeek API client, official catalog, pricing, telemetry, and CLI."""
import datetime as dt
import io
import json
import shutil
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from dass_aos.cli import main
from dass_aos.deepseek import (
    DEEPSEEK_ANTHROPIC_BASE_URL,
    DEEPSEEK_MODELS,
    DEEPSEEK_OPENAI_BASE_URL,
    DeepSeekAPIError,
    DeepSeekClient,
    build_chat_payload,
    claude_code_deepseek_env,
    estimate_deepseek_cost_usd,
    is_deepseek_peak_utc,
    resolve_deepseek_model,
)
from dass_aos.telemetry import _estimate_turn_cost_usd


class _FakeHTTPResponse:
    def __init__(self, payload: dict):
        self._data = json.dumps(payload).encode("utf-8")

    def read(self) -> bytes:
        return self._data

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class TestDeepSeekAPI(unittest.TestCase):
    def setUp(self):
        self.temp_dir = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_official_catalog_and_alias_resolution(self):
        self.assertIn("deepseek-flash", DEEPSEEK_MODELS)
        self.assertIn("deepseek-v4-pro", DEEPSEEK_MODELS)
        self.assertEqual(resolve_deepseek_model("deepseek-chat").id, "deepseek-flash")
        self.assertEqual(resolve_deepseek_model("deepseek-v4-flash").id, "deepseek-flash")
        self.assertEqual(resolve_deepseek_model("deepseek-reasoner").id, "deepseek-v4-pro")
        self.assertTrue(DEEPSEEK_MODELS["deepseek-flash"].vision)
        self.assertFalse(DEEPSEEK_MODELS["deepseek-v4-pro"].vision)
        self.assertEqual(DEEPSEEK_MODELS["deepseek-flash"].context_length, 1_000_000)
        with self.assertRaises(ValueError):
            resolve_deepseek_model("gpt-unknown")

    def test_peak_off_peak_pricing_and_telemetry_integration(self):
        # Wednesday 02:00 UTC -> peak; Saturday 02:00 UTC -> off-peak
        self.assertTrue(is_deepseek_peak_utc(dt.datetime(2026, 12, 9, 2, 0, tzinfo=dt.timezone.utc)))
        self.assertFalse(is_deepseek_peak_utc(dt.datetime(2026, 12, 12, 2, 0, tzinfo=dt.timezone.utc)))

        peak_cost = estimate_deepseek_cost_usd("deepseek-flash", 1_000_000, 1_000_000, 1_000_000, peak=True)
        off_cost = estimate_deepseek_cost_usd("deepseek-flash", 1_000_000, 1_000_000, 1_000_000, peak=False)
        self.assertAlmostEqual(peak_cost, 0.30 + 0.006 + 1.20, places=6)
        self.assertAlmostEqual(off_cost, peak_cost / 2.0, places=6)

        # Ensure telemetry routes deepseek-flash to DeepSeek pricing (not Gemini Flash $2.50/1M out)
        tel_cost = _estimate_turn_cost_usd("deepseek-flash", 0, 0, 1_000_000)
        self.assertLessEqual(tel_cost, 1.21)

    def test_payload_validation_and_thinking_tool_choice_guard(self):
        payload = build_chat_payload(
            [{"role": "user", "content": "hola"}],
            model="deepseek-chat",
            thinking=True,
            reasoning_effort="high",
            temperature=0.2,  # ignored in thinking mode
        )
        self.assertEqual(payload["model"], "deepseek-flash")
        self.assertEqual(payload["thinking"], {"type": "enabled"})
        self.assertEqual(payload["reasoning_effort"], "high")
        self.assertNotIn("temperature", payload)

        with self.assertRaises(ValueError):
            build_chat_payload(
                [{"role": "user", "content": "hola"}],
                thinking=True,
                tool_choice="required",
            )

        # Allowed when thinking is disabled
        ok_payload = build_chat_payload(
            [{"role": "user", "content": "hola"}],
            thinking=False,
            tool_choice="required",
            temperature=0.3,
        )
        self.assertEqual(ok_payload["tool_choice"], "required")
        self.assertEqual(ok_payload["temperature"], 0.3)

    def test_client_chat_preserves_reasoning_content_and_parses_usage(self):
        fake_raw = {
            "id": "chatcmpl-ds-1",
            "model": "deepseek-flash",
            "choices": [
                {
                    "index": 0,
                    "finish_reason": "tool_calls",
                    "message": {
                        "role": "assistant",
                        "content": "",
                        "reasoning_content": "First check the file.",
                        "tool_calls": [
                            {
                                "id": "call_1",
                                "type": "function",
                                "function": {"name": "read_file", "arguments": '{"path":"a.py"}'},
                            }
                        ],
                    },
                }
            ],
            "usage": {
                "prompt_tokens": 1000,
                "completion_tokens": 200,
                "total_tokens": 1200,
                "prompt_cache_hit_tokens": 800,
                "prompt_cache_miss_tokens": 200,
                "completion_tokens_details": {"reasoning_tokens": 120},
            },
        }
        client = DeepSeekClient(api_key="sk-test-key", base_url=DEEPSEEK_OPENAI_BASE_URL)
        with mock.patch("urllib.request.urlopen", return_value=_FakeHTTPResponse(fake_raw)) as m_open:
            resp = client.chat([{"role": "user", "content": "lee a.py"}], model="deepseek-flash")
            req = m_open.call_args[0][0]
            self.assertEqual(req.full_url, "https://api.deepseek.com/chat/completions")
            self.assertEqual(req.headers["Authorization"], "Bearer sk-test-key")

        self.assertEqual(resp.reasoning_content, "First check the file.")
        self.assertEqual(resp.usage.prompt_cache_hit_tokens, 800)
        self.assertEqual(resp.usage.reasoning_tokens, 120)
        msg = resp.as_assistant_message(include_reasoning=True)
        self.assertEqual(msg["reasoning_content"], "First check the file.")
        self.assertEqual(len(msg["tool_calls"]), 1)

    def test_missing_api_key_raises_clear_error(self):
        with mock.patch.dict("os.environ", {}, clear=True):
            client = DeepSeekClient()
            with self.assertRaises(DeepSeekAPIError):
                client.list_models()

    def test_claude_code_env_and_cli_models_json(self):
        env_map = claude_code_deepseek_env("deepseek-v4-pro")
        self.assertEqual(env_map["ANTHROPIC_BASE_URL"], DEEPSEEK_ANTHROPIC_BASE_URL)
        self.assertEqual(env_map["ANTHROPIC_MODEL"], "deepseek-v4-pro")

        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = main(["deepseek", "models", "--json"])
        self.assertEqual(rc, 0)
        models = json.loads(buf.getvalue())
        self.assertEqual({m["id"] for m in models}, {"deepseek-flash", "deepseek-v4-pro"})

        buf2 = io.StringIO()
        with redirect_stdout(buf2):
            rc2 = main(["deepseek", "env", "--model", "deepseek-flash", "--json"])
        self.assertEqual(rc2, 0)
        self.assertEqual(json.loads(buf2.getvalue())["ANTHROPIC_BASE_URL"], DEEPSEEK_ANTHROPIC_BASE_URL)

    def test_tui_controller_deepseek_session_multi_turn_and_in_memory_key(self):
        from dass_aos.tui.controller import SessionController

        ctrl = SessionController(project_root=self.temp_dir)
        sess = ctrl.create_named_session("ds-review", tool="deepseek")
        skey = f"{sess.tool}:{sess.session_id}"
        default_state = ctrl.configure_deepseek_session(skey, api_key="sk-ui-only")
        self.assertEqual(default_state["model"], "deepseek-flash")
        self.assertEqual(ctrl.set_deepseek_model(skey, "pro"), "deepseek-v4-pro")
        self.assertEqual(ctrl.set_deepseek_model(skey, "flash"), "deepseek-flash")
        state = ctrl.configure_deepseek_session(skey, api_key="sk-ui-only", model="deepseek-v4-pro")
        self.assertEqual(state["api_key"], "sk-ui-only")
        self.assertEqual(state["model"], "deepseek-v4-pro")

        fake_raw = {
            "id": "chatcmpl-ui-1",
            "model": "deepseek-v4-pro",
            "choices": [
                {
                    "index": 0,
                    "finish_reason": "stop",
                    "message": {
                        "role": "assistant",
                        "content": "Todo listo.",
                        "reasoning_content": "Revisando contexto.",
                    },
                }
            ],
            "usage": {
                "prompt_tokens": 120,
                "completion_tokens": 30,
                "total_tokens": 150,
                "prompt_cache_hit_tokens": 0,
                "prompt_cache_miss_tokens": 120,
                "completion_tokens_details": {"reasoning_tokens": 15},
            },
        }
        with mock.patch("urllib.request.urlopen", return_value=_FakeHTTPResponse(fake_raw)) as m_open:
            resp = ctrl.run_deepseek_turn(skey, "resume el estado")
            req = m_open.call_args[0][0]
            self.assertEqual(req.headers["Authorization"], "Bearer sk-ui-only")
        self.assertEqual(resp.content, "Todo listo.")
        # History keeps system + user + assistant (with reasoning_content) for multi-turn
        self.assertEqual(len(ctrl.deepseek_sessions[skey]["messages"]), 3)
        self.assertEqual(ctrl.deepseek_sessions[skey]["messages"][-1]["reasoning_content"], "Revisando contexto.")
        # API key is never written to disk
        self.assertFalse((self.temp_dir / ".aos" / "config.json").exists())


if __name__ == "__main__":
    unittest.main()
