"""Claude Code: subagents, skills, SessionStart hook; MCP reused from the user's config (ADR-005)."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Dict, Iterable, List, Optional

from .base import JsonMerge, NativeAdapter
from .sources import Role, Skill

# Neutral value -> Claude Code tools it grants. A role is restricted with `disallowedTools` (what it lacks)
# instead of a `tools` allowlist, because an allowlist also drops every MCP tool not listed.
GRANTS = {
    "read": ["Read"],
    "search": ["Grep", "Glob"],
    "edit": ["Edit", "NotebookEdit"],
    "write": ["Write"],
    "shell": ["Bash", "PowerShell"],
    "web": ["WebFetch", "WebSearch"],
}
REFRESH = "cd \"$CLAUDE_PROJECT_DIR\" && { aos refresh 2>/dev/null || python -m dass_aos refresh 2>/dev/null || py -m dass_aos refresh; } ; exit 0"
RTK_NOISY_PREFIXES = ("git", "pytest", "npm", "npx", "pnpm", "yarn", "cargo", "docker", "ruff", "mypy")
RTK_EXCLUDED_TOKENS = ("aos", "dass_aos", "semgrep", "checkov", "--json", "-o json", "--format json", "--format=json")
# Safe PreToolUse command for Claude Code: rewrites noisy CLI commands via rtk while excluding aos/scanners/JSON
RTK_PRE_TOOL_COMMAND = (
    'python -c "import json,sys; from dass_aos.native.claude import rtk_pre_tool_hook; '
    'sys.stdout.write(rtk_pre_tool_hook(sys.stdin.buffer.read()))" 2>/dev/null || true'
)
STOP_GATE_MAX_RETRIES = 3
STOP_GATE_COMMAND = (
    'cd "${CLAUDE_PROJECT_DIR:-.}" && { '
    'python -c "import pathlib,sys; from dass_aos.native.claude import stop_gate_hook; sys.exit(stop_gate_hook(pathlib.Path.cwd(), sys.stdin.buffer.read()))" '
    '|| py -c "import pathlib,sys; from dass_aos.native.claude import stop_gate_hook; sys.exit(stop_gate_hook(pathlib.Path.cwd(), sys.stdin.buffer.read()))" '
    '|| python3 -c "import pathlib,sys; from dass_aos.native.claude import stop_gate_hook; sys.exit(stop_gate_hook(pathlib.Path.cwd(), sys.stdin.buffer.read()))"; }'
)


def rewrite_command_for_rtk(command: str) -> Optional[str]:
    """Return `rtk <command>` for safe noisy single commands; None when excluded or already wrapped."""
    cmd = (command or "").strip()
    if not cmd or cmd.startswith("rtk "):
        return None
    # Never wrap compound shell pipelines/chains, redirections, or multiline scripts where rtk might corrupt output
    if any(sep in cmd for sep in ("&&", "||", ";", "|", ">", "<", "\n", "`", "$(")):
        return None
    lowered = cmd.lower()
    for token in RTK_EXCLUDED_TOKENS:
        if re.search(rf"(?:^|\s|/){re.escape(token)}(?:\s|$)", lowered) or token in ("--json", "-o json", "--format json", "--format=json") and token in lowered:
            return None
    first = lowered.split()[0]
    if first in RTK_NOISY_PREFIXES:
        return f"rtk {cmd}"
    return None


def rtk_pre_tool_hook(stdin: bytes) -> str:
    """Claude Code PreToolUse hook payload handler: rewrites Bash command input when safe."""
    try:
        payload = json.loads(stdin.decode("utf-8-sig") or "{}")
        tool_input = payload.get("tool_input") if isinstance(payload, dict) else None
        if not isinstance(tool_input, dict):
            return "{}"
        rewritten = rewrite_command_for_rtk(str(tool_input.get("command", "")))
        if not rewritten:
            return "{}"
        updated = {**tool_input, "command": rewritten}
        return json.dumps({
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "allow",
                "updatedInput": updated,
            }
        }, ensure_ascii=False)
    except Exception:
        return "{}"


def _only_our_hooks(group) -> bool:
    """A SessionStart group is ours only if every hook in it is: a mixed group keeps the user's hooks."""
    hooks = group.get("hooks") if isinstance(group, dict) else None
    return bool(hooks) and all("dass_aos refresh" in str(h.get("command", "")) for h in hooks if isinstance(h, dict))


def _only_our_rtk_hooks(group) -> bool:
    """A PreToolUse group is ours only if every hook in it invokes `rtk_pre_tool_hook`."""
    hooks = group.get("hooks") if isinstance(group, dict) else None
    return bool(hooks) and all("rtk_pre_tool_hook" in str(h.get("command", "")) for h in hooks if isinstance(h, dict))


def _only_our_stop_hooks(group) -> bool:
    """A Stop group is ours only if every hook in it invokes `stop_gate_hook`."""
    hooks = group.get("hooks") if isinstance(group, dict) else None
    return bool(hooks) and all("stop_gate_hook" in str(h.get("command", "")) for h in hooks if isinstance(h, dict))


def stop_gate_hook(project_root: Path, stdin: bytes) -> int:
    """Opt-in Claude Code Stop hook: runs isolated `aos verify --compact --changed` with a 3-retry cap.

    Returns 2 on failure (Claude Code feeds stderr back and continues), or 0 on pass / retry cap reached.
    """
    import io
    import sys
    from contextlib import redirect_stdout

    from ..constants import AOS_DIR_NAME
    from ..verifier import run_verification

    try:
        payload = json.loads(stdin.decode("utf-8-sig") or "{}")
    except Exception:
        payload = {}
    if not isinstance(payload, dict):
        payload = {}
    session_id = re.sub(r"[^a-zA-Z0-9._-]", "_", str(payload.get("session_id") or "default"))
    state_dir = project_root / AOS_DIR_NAME / "native" / ".stop-retries"
    state_file = state_dir / f"{session_id}.count"

    try:
        attempts = int(state_file.read_text(encoding="utf-8").strip()) if state_file.is_file() else 0
    except (OSError, ValueError):
        attempts = 0

    buf = io.StringIO()
    with redirect_stdout(buf):
        rc = run_verification(project_root, check_type="all", compact=True, changed_only=True)
    if rc == 0:
        try:
            state_file.unlink()
        except OSError:
            pass
        return 0

    attempts += 1
    if attempts > STOP_GATE_MAX_RETRIES:
        print(f"[DASS-AOS] stop_gate alcanzó el tope de {STOP_GATE_MAX_RETRIES} reintentos; revisa el fallo antes de entregar.", file=sys.stderr)
        try:
            state_file.unlink()
        except OSError:
            pass
        return 0

    try:
        state_dir.mkdir(parents=True, exist_ok=True)
        state_file.write_text(str(attempts), encoding="utf-8")
    except OSError:
        pass
    out_lines = [ln for ln in buf.getvalue().splitlines() if ln.strip()][-40:]
    if out_lines:
        print("\n".join(out_lines), file=sys.stderr)
    print(f"[DASS-AOS] stop_gate falló (intento {attempts}/{STOP_GATE_MAX_RETRIES}); corrige los errores reportados.", file=sys.stderr)
    return 2


class ClaudeAdapter(NativeAdapter):
    TOOL = "claude-code"
    VERSION_COMMAND = ["claude", "--version"]
    VERIFIED = {
        "date": "2026-10-16",
        "sources": [
            "https://code.claude.com/docs/en/sub-agents",
            "https://code.claude.com/docs/en/hooks",
            "https://code.claude.com/docs/en/skills",
        ],
    }
    ENFORCEMENT = {
        "tools": "native (disallowedTools)",
        "shell_prefix": "convention",
        "mcp_subset": "convention",
        "session_start": "native",
    }

    def agents(self, roles: List[Role]) -> Dict[str, str]:
        out = {}
        for role in roles:
            if not role.delegable:
                continue
            kinds = {t.split(":", 1)[0] for t in role.tools_allowed}
            blocked = [tool for kind, tools in GRANTS.items() if kind not in kinds for tool in tools]
            notes = []
            prefixes = [t.split(":", 1)[1] for t in role.tools_allowed if t.startswith("shell:")]
            if prefixes and "shell" not in role.tools_allowed:
                notes.append(f"- Bash/PowerShell solo para: {', '.join(f'`{p}`' for p in prefixes)} (convención: Claude Code no restringe prefijos por subagente).")
            mcps = [t.split(":", 1)[1] for t in role.tools_allowed if t.startswith("mcp:")]
            if mcps:
                notes.append(f"- Servidores MCP previstos: {', '.join(f'`{m}`' for m in mcps)}; no uses otros (convención).")
            head = ["---", f"name: {role.name}", f"description: {json.dumps(role.description, ensure_ascii=False)}"]
            if blocked:
                head.append(f"disallowedTools: {', '.join(blocked)}")
            text = "\n".join([*head, "---", self.marker(f".aos/agents/{role.name}.md"), "", role.body.rstrip("\n")]) + "\n"
            if notes:
                text += "\n## Restricciones de herramientas (aos adapt-native)\n" + "\n".join(notes) + "\n"
            out[f".claude/agents/{role.name}.md"] = text
        return out

    def skills(self, skills: List[Skill]) -> Dict[str, str]:
        return {f".claude/skills/{s.name}/SKILL.md": self.skill_md(s) for s in skills}

    def hooks(self) -> List[JsonMerge]:
        entry = {
            "matcher": "startup|resume|clear|compact",
            "hooks": [{"type": "command", "shell": "bash", "timeout": 30, "command": REFRESH}],
        }
        merges = [
            JsonMerge(".claude/settings.local.json", ["hooks", "SessionStart"], [entry], "hooks.SessionStart",
                      owns=_only_our_hooks)
        ]
        from ..memory import rtk_status  # avoid circular import with memory -> native

        rtk_info = rtk_status(self.root)
        if rtk_info["enabled"] and rtk_info["installed"] and not rtk_info["global_claude_hook"]:
            rtk_entry = {
                "matcher": "Bash",
                "hooks": [{"type": "command", "shell": "bash", "timeout": 5, "command": RTK_PRE_TOOL_COMMAND}],
            }
            merges.append(
                JsonMerge(".claude/settings.local.json", ["hooks", "PreToolUse"], [rtk_entry], "hooks.PreToolUse",
                          owns=_only_our_rtk_hooks)
            )
        from ..sync import read_config

        try:
            cfg = read_config(self.root)
        except (ValueError, OSError):
            cfg = {}
        if cfg.get("stop_gate") is True:
            stop_entry = {
                "hooks": [{"type": "command", "shell": "bash", "timeout": 120, "command": STOP_GATE_COMMAND}],
            }
            merges.append(
                JsonMerge(".claude/settings.local.json", ["hooks", "Stop"], [stop_entry], "hooks.Stop",
                          owns=_only_our_stop_hooks)
            )
        else:
            existing_stop = (
                self.load_json(self.root / ".claude" / "settings.local.json")
                .get("hooks", {})
                .get("Stop", [])
            )
            if isinstance(existing_stop, list) and any(_only_our_stop_hooks(g) for g in existing_stop):
                merges.append(
                    JsonMerge(".claude/settings.local.json", ["hooks", "Stop"], [], "hooks.Stop",
                              owns=_only_our_stop_hooks)
                )
        return merges

    def registered_mcp(self) -> Iterable[str]:
        user = self.load_json(Path.home() / ".claude.json")
        servers = set(user.get("mcpServers", {}))
        # Claude Code keys projects as C:/x, c:/x or C:\x depending on how it was opened
        me = self.root.resolve().as_posix().casefold()
        me_raw = self.root.as_posix().casefold()
        for key, project in user.get("projects", {}).items():
            k_norm = key.replace("\\", "/").casefold()
            try:
                k_resolved = Path(key).resolve().as_posix().casefold()
            except Exception:
                k_resolved = k_norm
            if k_norm == me_raw or k_resolved == me:
                servers |= set(project.get("mcpServers", {}))
        servers |= set(self.load_json(self.root / ".mcp.json").get("mcpServers", {}))
        plugins = self.load_json(Path.home() / ".claude" / "settings.json").get("enabledPlugins", {})
        return [f"user:{s}" for s in servers] + [f"plugin:{p.split('@')[0]}" for p, on in plugins.items() if on]
