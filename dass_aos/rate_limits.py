"""Claude Code subscription rate limits (5h / 7d) captured from the statusLine hook.

Claude Code only exposes `rate_limits` on the statusLine stdin JSON, so `aos statusline`
persists it to `~/.claude/aos-rate-limits.json` for the TUI. Stdlib only: runs every turn.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Dict, Optional, Tuple

WINDOWS = (("five_hour", "5h", 5 * 3600), ("seven_day", "7d", 7 * 86400))
_FILE_NAME = "aos-rate-limits.json"


def _file(claude_home: Optional[Path]) -> Path:
    return (claude_home if claude_home is not None else Path.home() / ".claude") / _FILE_NAME


def _windows(data: object, now: float) -> Dict[str, Tuple[float, float]]:
    """{window: (used_pct, resets_at)} for valid, not-yet-reset windows."""
    out: Dict[str, Tuple[float, float]] = {}
    if not isinstance(data, dict):
        return out
    for key, _label, _span in WINDOWS:
        win = data.get(key)
        if not isinstance(win, dict):
            continue
        try:
            pct, reset = float(win["used_percentage"]), float(win["resets_at"])
        except (KeyError, TypeError, ValueError):
            continue
        if reset > now:
            out[key] = (max(0.0, min(100.0, pct)), reset)
    return out


def load_rate_limits(claude_home: Optional[Path] = None) -> Dict[str, Tuple[float, float]]:
    try:
        data = json.loads(_file(claude_home).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return _windows(data, time.time())


def fmt_eta(seconds: float) -> str:
    seconds = max(0, int(seconds))
    d, rem = divmod(seconds, 86400)
    h, m = rem // 3600, (rem % 3600) // 60
    if d:
        return f"{d}d{h}h"
    return f"{h}h{m:02d}" if h else f"{m}m"


def statusline(raw: bytes, claude_home: Optional[Path] = None) -> str:
    """statusLine hook: persist `rate_limits` (atomic write) and return the status text."""
    try:
        payload = json.loads(raw.decode("utf-8", "replace") or "{}")
    except ValueError:
        payload = {}
    if not isinstance(payload, dict):
        payload = {}
    now = time.time()
    limits = payload.get("rate_limits")
    wins = _windows(limits, now)
    if wins:
        target = _file(claude_home)
        tmp = target.with_suffix(".tmp")
        try:
            tmp.write_text(json.dumps(limits), encoding="utf-8")
            os.replace(tmp, target)  # TUI may be reading concurrently
        except OSError:
            pass
    model = (payload.get("model") or {}).get("display_name") if isinstance(payload.get("model"), dict) else None
    parts = [f"[{model}]"] if model else []
    for key, label, _span in WINDOWS:
        if key in wins:
            pct, reset = wins[key]
            parts.append(f"{label} {pct:.0f}% ↻{fmt_eta(reset - now)}")
    return " · ".join(parts)


if __name__ == "__main__":
    import tempfile

    with tempfile.TemporaryDirectory() as d:
        home, now = Path(d), time.time()
        raw = json.dumps({
            "model": {"display_name": "Opus"},
            "rate_limits": {
                "five_hour": {"used_percentage": 72.4, "resets_at": now + 4800},
                "seven_day": {"used_percentage": 41, "resets_at": now - 1},  # expired → dropped
            },
        }).encode()
        line = statusline(raw, home)
        assert line.startswith("[Opus] · 5h 72% ↻1h"), line
        assert "7d" not in line
        got = load_rate_limits(home)
        assert list(got) == ["five_hour"] and round(got["five_hour"][0]) == 72
        assert statusline(b"{}", home) == "" and load_rate_limits(home)  # no rate_limits → keep last file
        assert fmt_eta(90061) == "1d1h" and fmt_eta(59) == "0m"
        print("ok")
