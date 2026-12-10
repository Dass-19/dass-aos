"""Formatting helpers and Rich renderables for DASS-AOS TUI."""
from __future__ import annotations

import datetime as dt
import difflib
import re
import time
from collections import Counter
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from rich.text import Text

from ..rate_limits import WINDOWS as RATE_WINDOWS, fmt_eta
from ..status import CHECKING, NEEDS_DECISION, READY, WORKING
from ..telemetry import (
    AgentSessionInfo,
    AgentTaskInfo,
    LiveEvent,
    RtkGainInfo,
    TelemetrySnapshot,
    WorkflowPhaseInfo,
)


def format_tokens_compact(n: int) -> str:
    """Format token counts compactly (e.g. 842, 17.6k, 1.45M)."""
    if n >= 1_000_000:
        return f"{n / 1_000_000:.2f}M"
    if n >= 1_000:
        return f"{n / 1_000:.1f}k"
    return str(n)


def semantic_bar(
    ratio: float,
    width: int = 10,
    good_high: bool = False,
    fixed_color: Optional[str] = None,
    track_color: str = "#182436",
) -> Text:
    """Clean single-tone semantic meter (`█` filled + dark track):
    - `fixed_color`: uses that exact hue.
    - `good_high=True` (e.g. Cache Hit %, Plan progress %): >=70% emerald, >=40% amber, <40% coral.
    - `good_high=False` (e.g. Budget usage %, Thinking overhead %): <=60% emerald, <=85% amber, >85% coral.
    """
    t = Text(no_wrap=True)
    clamped = max(0.0, min(1.0, float(ratio)))
    filled = max(1 if clamped > 0 else 0, int(round(width * clamped)))
    if fixed_color:
        color = fixed_color
    elif good_high:
        color = "#34d399" if clamped >= 0.70 else ("#fbbf24" if clamped >= 0.40 else "#f87171")
    else:
        color = "#34d399" if clamped <= 0.60 else ("#fbbf24" if clamped <= 0.85 else "#f87171")
    if filled > 0:
        t.append("█" * filled, style=color)
    if width > filled:
        t.append("█" * (width - filled), style=track_color)
    return t


def token_bar(part: int, total: int, width: int = 10, color: str = "#8aa8cc") -> Text:
    """Render a clean proportional usage bar for tables."""
    if total <= 0:
        return Text("█" * width, style="#182436", no_wrap=True)
    ratio = max(0.0, min(1.0, part / total))
    if color == "#34d399":
        return semantic_bar(ratio, width=width, good_high=True)
    return semantic_bar(ratio, width=width, fixed_color=color)


def _clip(text: str, limit: int) -> str:
    clean = " ".join(text.split())
    if len(clean) <= limit:
        return clean
    return clean[: max(1, limit - 1)] + "…"


# 9x8 pixel glyphs; each terminal cell shows two pixel rows via half blocks.
_GLYPHS = {
    "D": ("########.", "#########", "###...###", "###...###", "###...###", "###...###", "#########", "########."),
    "A": ("..#####..", ".#######.", "###...###", "###...###", "#########", "#########", "###...###", "###...###"),
    "S": (".########", "#########", "###......", "########.", ".########", "......###", "#########", "########."),
}
_WHITE = "#f8fafc"
_BAR_COLORS = ("#b89146", "#537195", "#844747", "#5b635d")  # ochre, slate blue, terracotta, olive
_BRAND_LIGHT = ("#d9b15f", "#8aa8cc", "#c46a6a", "#9aa59c")  # same hues, readable as text


def _logo_pixels() -> list:
    """12x52 pixel grid of colors (None = background): content, black gap, white rounded frame."""
    content = []
    for y in range(8):
        bar = [_BAR_COLORS[y // 2]] * 8  # 2px per bar; drawn as ▇ so a sliver separates them
        letters = [_WHITE if ch == "#" else None for ch in ".".join(_GLYPHS[c][y] for c in "DASS")]
        content.append(bar + [None] + letters)
    w = len(content[0]) + 4

    def side(inner):
        return [_WHITE, None] + inner + [None, _WHITE]

    frame = [None] + [_WHITE] * (w - 2) + [None]  # corners dropped = rounded
    gap = side([None] * (w - 4))
    return [frame, gap, *(side(r) for r in content), gap, frame]


def brand_lockup() -> Text:
    """Retro bars + white italic `DASS`, outlined black-then-white like the brand mark (6 rows, 57 cols)."""
    px = _logo_pixels()
    rows = len(px) // 2
    t = Text(no_wrap=True)
    for r in range(rows):
        t.append(" " * (rows - 1 - r))  # italic slant: one column per row
        for top, bot in zip(px[2 * r], px[2 * r + 1]):
            if top is None and bot is None:
                t.append(" ")
            elif top == bot:
                t.append("█" if top == _WHITE else "▇", style=top)
            elif bot is None:
                t.append("▀", style=top)
            elif top is None:
                t.append("▄", style=bot)
            else:
                t.append("▀", style=f"{top} on {bot}")
        t.append(" " * r)
        if r < rows - 1:
            t.append("\n")
    return t


def brand_lockup_compact(version: str = "") -> Text:
    """Single-line compact lockup preserving the four signature DASS-AOS bar hues."""
    t = Text(no_wrap=True)
    for color in _BAR_COLORS:
        t.append("▇", style=color)
    t.append(" DASS·AOS", style="bold #f8fafc")
    if version:
        t.append(f" v{version}", style="#64748b")
    return t


def state_badge(state: str) -> Text:
    """Styled status pill for the top header and KPI cards."""
    styles = {
        WORKING: ("bold #0b1120 on #fbbf24", " ● WORKING "),
        CHECKING: ("bold #0b1120 on #38bdf8", " ◎ CHECKING "),
        READY: ("bold #0b1120 on #34d399", " ✓ READY "),
        NEEDS_DECISION: ("bold #0b1120 on #f87171", " ! DECISION "),
    }
    style, label = styles.get(state, ("bold #e2e8f0 on #334155", f" {state} "))
    return Text(label, style=style, no_wrap=True)


def progress_bar_text(done: int, total: int, width: int = 10) -> Text:
    """Render a clean semantic progress bar with percentage and phase count on one line."""
    out = Text(no_wrap=True)
    if total <= 0:
        out.append("sin fases definidas", style="#64748b")
        return out
    pct = max(0.0, min(1.0, done / total))
    color = "#34d399" if done == total else ("#fbbf24" if done > 0 else "#38bdf8")
    out.append_text(semantic_bar(pct, width=width, fixed_color=color))
    out.append(f" {done}/{total} ({int(pct * 100)}%)", style=f"bold {color}")
    return out


def _fit_kpi_lines(lines: Sequence[Text], inner_width: int) -> Text:
    """Truncate each styled KPI line to `inner_width` so cards never wrap at narrow widths."""
    limit = max(12, inner_width)
    out = Text(no_wrap=True, overflow="ellipsis")
    for idx, line in enumerate(lines):
        if idx > 0:
            out.append("\n")
        clipped = line.copy()
        clipped.truncate(limit, overflow="ellipsis")
        out.append_text(clipped)
    return out


def format_kpi_plan(snap: TelemetrySnapshot, inner_width: int = 28) -> Text:
    """KPI 1 (Estado & Plan): Progress bar ONLY when an active plan exists; clean status summary when READY."""
    rep = snap.status_report
    led_color = "#34d399" if rep.state == READY else ("#fbbf24" if rep.state == WORKING else ("#38bdf8" if rep.state == CHECKING else "#f87171"))
    l1 = Text(no_wrap=True)
    l1.append("● ", style=f"bold {led_color}")
    l1.append_text(state_badge(rep.state))
    if rep.plan:
        title = rep.plan.title
        if title.lower().startswith("plan:"):
            title = title[5:].strip()
        l2 = Text(_clip(title, inner_width), style="bold #f8fafc", no_wrap=True)
        l3 = Text(no_wrap=True)
        l3.append("Fases: ", style="#94a3b8")
        bar_w = max(5, min(11, inner_width - 18))
        l3.append_text(progress_bar_text(rep.plan.done, rep.plan.total, width=bar_w))
        lines = [l1, l2, l3]
        if rep.next_task:
            lines.append(Text("▸ " + _clip(rep.next_task, max(10, inner_width - 2)), style="#8aa8cc", no_wrap=True))
        return _fit_kpi_lines(lines, inner_width)
    l1.append(" Sin plan" if inner_width < 29 else "  Sin plan activo", style="#94a3b8")
    l2 = Text(f"Archivados: {len(snap.archived_plans)} plan(es)", style="#cbd5e1", no_wrap=True)
    if snap.archived_plans:
        l3 = Text(f"Último: {snap.archived_plans[-1].stem}", style="#8aa8cc", no_wrap=True)
    else:
        l3 = Text("Workspace listo", style="#8aa8cc", no_wrap=True)
    l4 = Text("▸ aos plan new …" if inner_width < 30 else "▸ aos plan new feature --title …", style="#64748b", no_wrap=True)
    return _fit_kpi_lines([l1, l2, l3, l4], inner_width)


def format_kpi_agents(snap: TelemetrySnapshot, inner_width: int = 28) -> Text:
    """KPI 2 (Agentes & Tasks): Clean key-value summary without decorative bars."""
    running_sessions = [s for s in snap.sessions if s.status in ("running", "busy", "active")]
    pending_sessions = [s for s in snap.sessions if s.status == "pending"]
    running_tasks = [tk for tk in snap.tasks if tk.status in ("running", "in_progress")]

    claude_n = sum(1 for s in snap.sessions if s.tool == "claude-code")
    agy_n = sum(1 for s in snap.sessions if s.tool == "antigravity")

    led = "#fbbf24" if pending_sessions else ("#34d399" if running_sessions else "#8aa8cc")
    l1 = Text(no_wrap=True)
    l1.append("● ", style=f"bold {led}")
    l1.append(f"Activas: {len(running_sessions)}", style="bold #34d399" if running_sessions else "bold #f8fafc")
    if pending_sessions:
        l1.append(f" (!{len(pending_sessions)})", style="bold #fbbf24")
    l1.append(f" │ Tot: {len(snap.sessions)}" if inner_width < 27 else f" │ Total: {len(snap.sessions)}", style="#94a3b8")

    l2 = Text(no_wrap=True)
    if inner_width < 29:
        l2.append("CC: ", style="#94a3b8")
        l2.append(f"{claude_n}", style="bold #d9b15f" if claude_n else "#64748b")
        l2.append(" · Agy: ", style="#94a3b8")
        l2.append(f"{agy_n}", style="bold #8aa8cc" if agy_n else "#64748b")
    else:
        l2.append("Claude: ", style="#94a3b8")
        l2.append(f"{claude_n}", style="bold #d9b15f" if claude_n else "#64748b")
        l2.append(" · Antigravity: ", style="#94a3b8")
        l2.append(f"{agy_n}", style="bold #8aa8cc" if agy_n else "#64748b")

    l3 = Text(no_wrap=True)
    l3.append("Tasks bg: ", style="#94a3b8")
    l3.append(f"{len(running_tasks)} run", style="bold #fbbf24" if running_tasks else "#cbd5e1")
    l3.append(f" / {len(snap.tasks)}", style="#64748b")

    tok = snap.tokens
    if tok.input_tokens or tok.output_tokens:
        tok_line = f"Tok: {format_tokens_compact(tok.input_tokens)} in · {format_tokens_compact(tok.output_tokens)} out"
        if tok.total_cost_usd > 0:
            prefix = "~$" if tok.cost_estimated else "$"
            tok_line += f" ({prefix}{tok.total_cost_usd:.0f})"
        l4 = Text(tok_line, style="#8aa8cc", no_wrap=True)
    else:
        sub_n = sum(len(s.subagents) for s in snap.sessions)
        l4 = Text(f"Subagentes: {sub_n}", style="#94a3b8", no_wrap=True)
    return _fit_kpi_lines([l1, l2, l3, l4], inner_width)


def format_kpi_git(snap: TelemetrySnapshot, inner_width: int = 28) -> Text:
    """KPI 3 (Git Workspace): Clean key-value summary of branch, modified/untracked files, and last commit."""
    if not snap.git.available:
        return _fit_kpi_lines([Text("○ No es repositorio Git", style="#64748b", no_wrap=True)], inner_width)
    led = "#34d399" if snap.git.clean else "#fbbf24"
    l1 = Text(no_wrap=True)
    l1.append("● ", style=f"bold {led}")
    l1.append("⎇ ", style="#34d399")
    l1.append(snap.git.branch, style="bold #f8fafc")
    if snap.git.clean:
        l2 = Text("Estado: ✓ Árbol limpio", style="bold #34d399", no_wrap=True)
        l3 = Text("0 archivos pendientes", style="#94a3b8", no_wrap=True)
    else:
        total = len(snap.git.changes)
        untracked = sum(1 for c in snap.git.changes if "?" in c.code)
        modified = total - untracked
        l2 = Text(no_wrap=True)
        l2.append("Estado: ", style="#94a3b8")
        l2.append(f"{total} cambios" if inner_width < 30 else f"{total} cambio(s) sin commit", style="bold #fbbf24")
        l3 = Text(
            f"Mod: {modified} · Nuevos: {untracked}" if inner_width < 28 else f"Modificados: {modified} · Nuevos: {untracked}",
            style="#cbd5e1",
            no_wrap=True,
        )
    lines = [l1, l2, l3]
    if snap.git.recent_commits:
        lines.append(Text(f"HEAD: {snap.git.recent_commits[0]}", style="#8aa8cc", no_wrap=True))
    return _fit_kpi_lines(lines, inner_width)


def format_kpi_health(snap: TelemetrySnapshot, inner_width: int = 28) -> Text:
    """KPI 4 (Salud Harness): Doctor status + real Always-On budget meter (~tokens / 3k warn limit)."""
    err_n = sum(1 for f in snap.doctor_findings if f.level == "error")
    warn_n = sum(1 for f in snap.doctor_findings if f.level == "warn")
    led = "#f87171" if err_n else ("#fbbf24" if warn_n else "#34d399")
    l1 = Text(no_wrap=True)
    l1.append("● ", style=f"bold {led}")
    l1.append("Doctor: ", style="#94a3b8")
    l1.append(f"{err_n} err", style="bold #f87171" if err_n else "bold #34d399")
    l1.append(" │ ", style="#475569")
    l1.append(f"{warn_n} warn", style="bold #fbbf24" if warn_n else "bold #34d399")

    # Real metric with a real cap: Always-On tokens per turn vs 3.0k warning threshold (12,000 chars)
    always_on = sum(w.est_tokens for w in snap.tokens.harness_weights if w.cost_class == "always-on")
    always_files = max(1, sum(w.files for w in snap.tokens.harness_weights if w.cost_class == "always-on"))
    per_file_tok = always_on // always_files
    budget_ratio = min(1.0, per_file_tok / 3000.0) if per_file_tok else 0.0
    l2 = Text(no_wrap=True)
    l2.append("Reglas: ", style="#94a3b8")
    bar_w = 6 if inner_width < 27 else 7
    l2.append_text(semantic_bar(budget_ratio, width=bar_w, good_high=False))
    suffix = f" {format_tokens_compact(per_file_tok)}/3k" if inner_width < 27 else f" {format_tokens_compact(per_file_tok)}/3k tok"
    l2.append(suffix, style="#cbd5e1")

    high_g = sum(1 for g in snap.gotchas if g["severity"] in ("critical", "high"))
    l3 = Text(no_wrap=True)
    l3.append(f"Gotchas: {len(snap.gotchas)}", style="#e2e8f0")
    if high_g:
        l3.append(f" ({high_g} hi)", style="bold #f87171")
    l3.append(f" · Specs: {len(snap.specs)}", style="#94a3b8")

    up_to_date = all("día" in v.lower() for v in snap.native_tools.values()) if snap.native_tools else True
    l4 = Text(no_wrap=True)
    l4.append("Nativos: ", style="#94a3b8")
    status_lbl = ("ok" if up_to_date else "old") if inner_width < 29 else ("al día" if up_to_date else "desact.")
    l4.append(status_lbl, style="bold #34d399" if up_to_date else "bold #fbbf24")
    l4.append(f" ({len(snap.native_tools)}) · ADRs: {len(snap.adrs)}", style="#64748b")
    return _fit_kpi_lines([l1, l2, l3, l4], inner_width)


def format_kpi_tok_input(snap: TelemetrySnapshot, inner_width: int = 28) -> Text:
    """Token tab KPI 1: Input tokens + labeled share of billable tokens + top category."""
    tok = snap.tokens
    billable = tok.input_tokens + tok.output_tokens
    ratio = (tok.input_tokens / billable) if billable else 0.0
    pct_in = int(round(ratio * 100))
    l1 = Text(no_wrap=True)
    l1.append("● ", style="bold #d9b15f")
    l1.append(f"{format_tokens_compact(tok.input_tokens)} tok", style="bold #f8fafc")
    l1.append(" enviados", style="#94a3b8")

    l2 = Text(no_wrap=True)
    l2.append("In/Out: " if inner_width < 28 else "In vs Out: ", style="#94a3b8")
    l2.append_text(semantic_bar(ratio, width=7 if inner_width < 28 else 8, fixed_color="#d9b15f"))
    l2.append(f" {pct_in}% in", style="bold #d9b15f")

    if tok.by_category:
        top = tok.by_category[0]
        l3 = Text(f"Top: {top.name}" if inner_width < 28 else f"Mayor gasto: {top.name}", style="#e2e8f0", no_wrap=True)
        l4 = Text(f"{format_tokens_compact(top.total_tokens)} tok · {top.calls} calls", style="#8aa8cc", no_wrap=True)
        return _fit_kpi_lines([l1, l2, l3, l4], inner_width)
    l3 = Text("Sin turnos registrados", style="#64748b", no_wrap=True)
    return _fit_kpi_lines([l1, l2, l3], inner_width)


def format_kpi_tok_cache(snap: TelemetrySnapshot, inner_width: int = 28) -> Text:
    """Token tab KPI 2: Prompt cache reads & Cache Hit Rate bar (0-100%, emerald when high)."""
    tok = snap.tokens
    denom = tok.input_tokens + tok.cache_read_tokens
    ratio = (tok.cache_read_tokens / denom) if denom else 0.0
    hit_pct = int(round(ratio * 100))
    led = "#34d399" if hit_pct >= 70 else ("#fbbf24" if hit_pct >= 40 else "#f87171")
    l1 = Text(no_wrap=True)
    l1.append("● ", style=f"bold {led}")
    l1.append(f"{format_tokens_compact(tok.cache_read_tokens)} tok", style="bold #f8fafc")
    l1.append(" caché" if inner_width < 27 else " de caché", style="#94a3b8")

    l2 = Text(no_wrap=True)
    l2.append("Hit: " if inner_width < 27 else "Hit rate:  ", style="#94a3b8")
    l2.append_text(semantic_bar(ratio, width=8, good_high=True))
    l2.append(f" {hit_pct}%", style=f"bold {led}")

    l3 = Text(f"Leído: {format_tokens_compact(denom)} tok" if inner_width < 27 else f"Total leído: {format_tokens_compact(denom)} tok", style="#cbd5e1", no_wrap=True)
    l4 = Text("Ahorro input repetido", style="#64748b", no_wrap=True)
    return _fit_kpi_lines([l1, l2, l3, l4], inner_width)


def format_kpi_tok_output(snap: TelemetrySnapshot, inner_width: int = 28) -> Text:
    """Token tab KPI 3: Generated output, labeled Thinking % bar & top tool."""
    tok = snap.tokens
    think_ratio = (tok.thinking_tokens / tok.output_tokens) if tok.output_tokens else 0.0
    think_pct = int(round(think_ratio * 100))
    l1 = Text(no_wrap=True)
    l1.append("● ", style="bold #c46a6a")
    l1.append(f"{format_tokens_compact(tok.output_tokens)} tok", style="bold #f8fafc")
    l1.append(" out" if inner_width < 27 else " generados", style="#94a3b8")

    l2 = Text(no_wrap=True)
    l2.append("Think: " if inner_width < 29 else "Thinking: ", style="#94a3b8")
    l2.append_text(semantic_bar(think_ratio, width=6 if inner_width < 29 else 8, fixed_color="#c46a6a"))
    l2.append(f" {think_pct}% ({format_tokens_compact(tok.thinking_tokens)})", style="bold #c46a6a")

    ratio_io = (tok.input_tokens / tok.output_tokens) if tok.output_tokens else 0.0
    l3 = Text(f"In/Out: {ratio_io:.1f}x" if inner_width < 27 else f"Relación In/Out: {ratio_io:.1f}x", style="#cbd5e1", no_wrap=True)
    lines = [l1, l2, l3]
    if tok.by_tool:
        lines.append(Text(f"Top: {tok.by_tool[0].name} ({tok.by_tool[0].calls})", style="#8aa8cc", no_wrap=True))
    return _fit_kpi_lines(lines, inner_width)


def format_rtk_gain_banner(rtk: RtkGainInfo) -> Text:
    """Compact one-line banner for Tab 6 (Tokens): 'Ahorro RTK' or a discreet one-line hint when absent."""
    t = Text(no_wrap=True, overflow="ellipsis")
    t.append("Ahorro RTK: ", style="bold #d9b15f")
    if not rtk.available:
        t.append("rtk no instalado (opcional: comprime salidas CLI ruidosas en 60-90%)", style="#64748b")
        return t
    if rtk.saved_tokens > 0 or rtk.saved_pct > 0:
        t.append(f"{format_tokens_compact(rtk.saved_tokens)} tokens ahorrados", style="bold #34d399")
        if rtk.saved_pct > 0:
            t.append(f" ({int(round(rtk.saved_pct))}%)", style="bold #8aa8cc")
        if rtk.commands > 0:
            t.append(f" · {rtk.commands} cmd(s)", style="#94a3b8")
    else:
        t.append("0 tokens ahorrados aún (rtk activo en PATH)", style="#94a3b8")
    return t


def _limit_style(pct: float) -> str:
    if pct >= 85:
        return "bold #0b1120 on #f87171"
    return "bold #fbbf24" if pct >= 60 else "#94a3b8"


def format_rate_limits_header(snap: TelemetrySnapshot, now: float, show_weekly: bool = True) -> Text:
    """Header chip: `5h 72% ↻1h20 · 7d 41%` (empty when Claude Code hasn't reported limits)."""
    t = Text(no_wrap=True)
    for key, label, _span in RATE_WINDOWS:
        if key not in snap.rate_limits or (key == "seven_day" and not show_weekly):
            continue
        pct, reset = snap.rate_limits[key]
        t.append("  ·  " if t.plain else "", style="#475569")
        t.append(f"{label} {pct:.0f}%", style=_limit_style(pct))
        if key == "five_hour":
            t.append(f" ↻{fmt_eta(reset - now)}", style="#64748b")
    return t


def _limit_line(label: str, pct: float, reset: float, now: float, inner_width: int) -> Text:
    line = Text(no_wrap=True)
    line.append(f"{label} ", style="#94a3b8")
    line.append_text(semantic_bar(pct / 100.0, width=6 if inner_width < 29 else 8))
    line.append(f" {pct:.0f}%", style=_limit_style(pct) if pct >= 60 else "bold #34d399")
    line.append(f" ↻{fmt_eta(reset - now)}", style="#64748b")
    return line


def _limit_pace(pct: float, reset: float, span: float, now: float) -> Text:
    """Linear projection over the rolling window: when would 100% be hit at the current pace?"""
    start = reset - span
    elapsed = now - start
    if pct < 1 or elapsed <= 0:
        return Text("Ritmo 5h: holgado", style="#64748b", no_wrap=True)
    hit_at = start + elapsed * 100.0 / pct
    if hit_at >= reset:
        return Text("Ritmo 5h: llega al reset", style="#34d399", no_wrap=True)
    return Text(f"Agota 5h ~{dt.datetime.fromtimestamp(hit_at):%H:%M}", style="bold #fbbf24", no_wrap=True)


def format_kpi_tok_context(snap: TelemetrySnapshot, inner_width: int = 28, now: Optional[float] = None) -> Text:
    """Token tab KPI 4: Claude Code 5h/7d limits + cost when reported; else Cost, Context, Harness & RTK."""
    tok = snap.tokens
    if snap.rate_limits:
        now = time.time() if now is None else now
        lines = [
            _limit_line(label, *snap.rate_limits[key], now, inner_width)
            for key, label, _span in RATE_WINDOWS
            if key in snap.rate_limits
        ]
        if "five_hour" in snap.rate_limits:
            lines.append(_limit_pace(*snap.rate_limits["five_hour"], RATE_WINDOWS[0][2], now))
        cost = Text(no_wrap=True)
        if tok.total_cost_usd > 0:
            prefix = "~$" if tok.cost_estimated else "$"
            cost.append(f"Costo: {prefix}{tok.total_cost_usd:.2f}", style="bold #34d399")
        else:
            cost.append("Costo: n/d", style="#64748b")
        cost.append(f" ({len(tok.by_session)} ses.)", style="#94a3b8")
        lines.append(cost)
        return _fit_kpi_lines(lines[:4], inner_width)
    l1 = Text(no_wrap=True)
    l1.append("● ", style="bold #34d399")
    if tok.total_cost_usd > 0:
        prefix = "~$" if tok.cost_estimated else "$"
        l1.append(f"{prefix}{tok.total_cost_usd:.2f}" if inner_width < 29 else f"Costo: {prefix}{tok.total_cost_usd:.2f} USD", style="bold #34d399")
    else:
        l1.append("Costo: n/d", style="#64748b")
    l1.append(f" ({len(tok.by_session)} ses.)", style="#94a3b8")

    l2 = Text(no_wrap=True)
    l2.append("Ctx: " if inner_width < 27 else "Último Ctx: ", style="#94a3b8")
    l2.append(f"{format_tokens_compact(tok.context_window_tokens)} tok", style="bold #fbbf24")

    always_on = sum(w.est_tokens for w in tok.harness_weights if w.cost_class == "always-on")
    l3 = Text(
        f"Fijo: ~{format_tokens_compact(always_on)}/turno" if inner_width < 29 else f"Harness fijo: ~{format_tokens_compact(always_on)} tok/turno",
        style="#cbd5e1",
        no_wrap=True,
    )
    rtk = tok.rtk_gain
    if rtk.available and (rtk.saved_tokens > 0 or rtk.saved_pct > 0):
        l4 = Text(f"RTK: {format_tokens_compact(rtk.saved_tokens)} ({int(round(rtk.saved_pct))}%)", style="bold #34d399", no_wrap=True)
    elif rtk.available:
        l4 = Text("RTK: 0 tok (activo)", style="#8aa8cc", no_wrap=True)
    else:
        l4 = Text("RTK: no instalado", style="#64748b", no_wrap=True)
    return _fit_kpi_lines([l1, l2, l3, l4], inner_width)


def format_live_event(ev: LiveEvent) -> Text:
    """Format one event row for the real-time feed in DASS brand hues."""
    level_styles = {
        "success": ("✓", "#5ec49b"),
        "warn": ("▲", "#d9b15f"),
        "error": ("✖", "#c46a6a"),
        "info": ("•", "#d9b15f"),
    }
    icon, color = level_styles.get(ev.level, ("•", "#94a3b8"))
    t = Text()
    t.append(f"{ev.timestamp} ", style="#64748b")
    t.append(f"{icon} ", style=f"bold {color}")
    t.append(f"[{ev.source}] ", style="bold #8aa8cc")
    t.append(ev.message, style="#e2e8f0")
    return t


_DIFF_HUNK_RE = re.compile(r"^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@ ?(.*)$")
_DIFF_COMBINED_HUNK_RE = re.compile(r"^(@{3,}) (.*?) \1 ?(.*)$")
_COMMIT_PREFIX_RE = re.compile(r"^([a-zA-Z]+(?:\([^)]+\))?!?:)\s*(.*)$")
_CTRL_CHARS_RE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
_MAX_INLINE_DIFF_CHARS = 600
_MAX_MD_DIFF_BYTES = 256 * 1024
_MAX_SYNTAX_LINE_CHARS = 500

# Explicit language overrides for modern software & AI extensions/filenames (Pygments handles ~600 more automatically)
_EXT_LEXER_OVERRIDES: Dict[str, Tuple[str, str]] = {
    ".py": ("python", "Python"),
    ".pyi": ("python", "Python Stub"),
    ".ts": ("typescript", "TypeScript"),
    ".mts": ("typescript", "TypeScript"),
    ".cts": ("typescript", "TypeScript"),
    ".tsx": ("tsx", "TypeScript TSX"),
    ".js": ("javascript", "JavaScript"),
    ".mjs": ("javascript", "JavaScript"),
    ".cjs": ("javascript", "JavaScript"),
    ".jsx": ("jsx", "JavaScript JSX"),
    ".md": ("markdown", "Markdown"),
    ".mdx": ("markdown", "MDX"),
    ".mdc": ("markdown", "Cursor Rule"),
    ".ipynb": ("json", "Jupyter Notebook"),
    ".jsonl": ("json", "JSONL"),
    ".ndjson": ("json", "NDJSON"),
    ".json": ("json", "JSON"),
    ".jsonc": ("json", "JSONC"),
    ".yaml": ("yaml", "YAML"),
    ".yml": ("yaml", "YAML"),
    ".toml": ("toml", "TOML"),
    ".sql": ("sql", "SQL"),
    ".rs": ("rust", "Rust"),
    ".go": ("go", "Go"),
    ".java": ("java", "Java"),
    ".kt": ("kotlin", "Kotlin"),
    ".kts": ("kotlin", "Kotlin Script"),
    ".cs": ("csharp", "C#"),
    ".cpp": ("cpp", "C++"),
    ".cc": ("cpp", "C++"),
    ".hpp": ("cpp", "C++ Header"),
    ".c": ("c", "C"),
    ".h": ("c", "C Header"),
    ".rb": ("ruby", "Ruby"),
    ".php": ("php", "PHP"),
    ".swift": ("swift", "Swift"),
    ".dart": ("dart", "Dart"),
    ".ex": ("elixir", "Elixir"),
    ".exs": ("elixir", "Elixir"),
    ".zig": ("zig", "Zig"),
    ".lua": ("lua", "Lua"),
    ".r": ("r", "R"),
    ".jl": ("julia", "Julia"),
    ".cu": ("cuda", "CUDA"),
    ".cuh": ("cuda", "CUDA Header"),
    ".sol": ("solidity", "Solidity"),
    ".sh": ("bash", "Shell"),
    ".bash": ("bash", "Bash"),
    ".zsh": ("bash", "Zsh"),
    ".ps1": ("powershell", "PowerShell"),
    ".psm1": ("powershell", "PowerShell"),
    ".bat": ("bat", "Batch"),
    ".cmd": ("bat", "Batch"),
    ".html": ("html", "HTML"),
    ".htm": ("html", "HTML"),
    ".xml": ("xml", "XML"),
    ".svg": ("xml", "SVG"),
    ".css": ("css", "CSS"),
    ".tcss": ("css", "Textual CSS"),
    ".scss": ("scss", "SCSS"),
    ".less": ("less", "LESS"),
    ".vue": ("html", "Vue"),
    ".svelte": ("html", "Svelte"),
    ".astro": ("html", "Astro"),
    ".tf": ("terraform", "Terraform"),
    ".tfvars": ("terraform", "Terraform"),
    ".hcl": ("terraform", "HCL"),
    ".proto": ("protobuf", "Protobuf"),
    ".graphql": ("graphql", "GraphQL"),
    ".gql": ("graphql", "GraphQL"),
    ".prisma": ("graphql", "Prisma"),
    ".ini": ("ini", "INI"),
    ".cfg": ("ini", "Config"),
    ".conf": ("ini", "Config"),
    ".env": ("ini", "Env"),
    ".csv": ("text", "CSV"),
    ".tsv": ("text", "TSV"),
    ".txt": ("text", "Texto"),
    ".rst": ("rst", "reST"),
    ".tex": ("latex", "LaTeX"),
    ".dockerfile": ("docker", "Dockerfile"),
    ".nix": ("nix", "Nix"),
}

_NAME_LEXER_OVERRIDES: Dict[str, Tuple[str, str]] = {
    "dockerfile": ("docker", "Dockerfile"),
    "containerfile": ("docker", "Containerfile"),
    "makefile": ("make", "Makefile"),
    "gnumakefile": ("make", "Makefile"),
    "cmakelists.txt": ("cmake", "CMake"),
    "jenkinsfile": ("groovy", "Jenkinsfile"),
    "vagrantfile": ("ruby", "Vagrantfile"),
    "gemfile": ("ruby", "Gemfile"),
    "procfile": ("ini", "Procfile"),
    ".gitignore": ("ini", "Gitignore"),
    ".dockerignore": ("ini", "Dockerignore"),
    ".editorconfig": ("ini", "EditorConfig"),
}

_LEXER_CACHE: Dict[str, Tuple[Any, str]] = {}


def _resolve_lexer(rel_path: str) -> Tuple[Any, str]:
    """Return `(pygments_lexer_or_None, human_language_label)` with O(1) memoization."""
    if not rel_path:
        return None, ""
    name = Path(rel_path).name
    low_name = name.lower()
    ext = Path(rel_path).suffix.lower()
    cache_key = low_name if low_name in _NAME_LEXER_OVERRIDES or low_name.startswith((".env", "dockerfile")) else (ext or low_name)
    if cache_key in _LEXER_CACHE:
        return _LEXER_CACHE[cache_key]

    alias: Optional[str] = None
    label = ""
    if low_name in _NAME_LEXER_OVERRIDES:
        alias, label = _NAME_LEXER_OVERRIDES[low_name]
    elif low_name.startswith("dockerfile.") or low_name.startswith("containerfile."):
        alias, label = "docker", "Dockerfile"
    elif low_name.startswith(".env."):
        alias, label = "ini", "Env"
    elif ext in _EXT_LEXER_OVERRIDES:
        alias, label = _EXT_LEXER_OVERRIDES[ext]

    lexer = None
    try:
        from pygments.lexers import get_lexer_by_name, get_lexer_for_filename
        from pygments.util import ClassNotFound

        if alias and alias != "text":
            try:
                lexer = get_lexer_by_name(alias, stripnl=False)
            except ClassNotFound:
                lexer = None
        if lexer is None and alias != "text":
            try:
                lexer = get_lexer_for_filename(name, stripnl=False)
                if not label:
                    label = lexer.name
            except ClassNotFound:
                lexer = None
    except ImportError:
        lexer = None

    result = (lexer, label)
    if len(_LEXER_CACHE) > 256:
        _LEXER_CACHE.clear()
    _LEXER_CACHE[cache_key] = result
    return result


def detect_diff_language(rel_path: str) -> str:
    """Return concise human language/format name for a file path."""
    _, label = _resolve_lexer(rel_path)
    return label


def _token_fg_color(tok_type: Any, base_fg: str) -> str:
    """Map Pygments token types to a crisp dark-mode palette readable over normal/add/del diff tints."""
    name = str(tok_type)
    if name.startswith("Token.Comment"):
        return "#7c90aa"
    if name.startswith("Token.Keyword") or name.startswith("Token.Operator.Word"):
        return "#c4b5fd"
    if name.startswith("Token.Literal.String"):
        return "#fcd34d"
    if name.startswith("Token.Literal.Number"):
        return "#fdba74"
    if name.startswith(("Token.Name.Function", "Token.Name.Class", "Token.Name.Decorator")):
        return "#7dd3fc"
    if name.startswith(("Token.Name.Tag", "Token.Name.Attribute", "Token.Name.Builtin")):
        return "#93c5fd"
    if name.startswith("Token.Generic.Heading") or name.startswith("Token.Generic.Subheading"):
        return "#93c5fd"
    if name.startswith("Token.Generic.Strong"):
        return "#f8fafc"
    if name.startswith("Token.Generic.Emph"):
        return "#d8b4fe"
    return base_fg


def _syntax_body_text(clean_text: str, lexer: Any, base_fg: str, bg: str = "") -> Text:
    """Build a styled `Text` for one diff body line with Pygments syntax colors + optional diff tint bg."""
    bg_suffix = f" on {bg}" if bg else ""
    t = Text(no_wrap=True)
    if not clean_text:
        return t
    if lexer is None or len(clean_text) > _MAX_SYNTAX_LINE_CHARS:
        t.append(clean_text, style=f"{base_fg}{bg_suffix}")
        return t
    try:
        for tok_type, val in lexer.get_tokens(clean_text):
            if not val:
                continue
            fg = _token_fg_color(tok_type, base_fg)
            tok_name = str(tok_type)
            bold = "bold " if tok_name.startswith(("Token.Generic.Heading", "Token.Generic.Strong")) else ""
            t.append(val, style=f"{bold}{fg}{bg_suffix}")
        # Trim trailing newline Pygments sometimes appends
        if t.plain.endswith("\n") and not clean_text.endswith("\n"):
            t = t[:len(clean_text)]
        return t
    except Exception:
        t = Text(no_wrap=True)
        t.append(clean_text, style=f"{base_fg}{bg_suffix}")
        return t


def _wrap_diff_body(body: Text, max_body_w: Optional[int]) -> List[Text]:
    """Soft-wrap a styled `Text` line into segments <= `max_body_w` preserving every Rich span."""
    if not max_body_w or max_body_w < 16 or len(body) <= max_body_w:
        return [body]
    chunks: List[Text] = []
    plain = body.plain
    pos = 0
    total = len(plain)
    while pos < total:
        end = min(total, pos + max_body_w)
        if end < total:
            # Prefer wrapping on a word boundary in the second half of the line
            space_at = plain.rfind(" ", pos + max(8, max_body_w // 2), end + 1)
            if space_at > pos:
                end = space_at + 1
        chunks.append(body[pos:end])
        pos = end
    return chunks or [body]


def _compose_gutter_rows(
    kind: str,
    old_no: Optional[int],
    new_no: Optional[int],
    body: Text,
    gutter_w: int,
    max_width: Optional[int] = None,
) -> List[Text]:
    """Combine a diff gutter with a syntax/inline-styled body, soft-wrapping long lines cleanly."""
    o_str = f"{old_no:>{gutter_w}}" if old_no is not None else " " * gutter_w
    n_str = f"{new_no:>{gutter_w}}" if new_no is not None else " " * gutter_w
    gutter_len = (gutter_w * 2) + 6  # `old new │ ± `
    body_limit = (max_width - gutter_len) if (max_width and max_width > gutter_len + 16) else None
    segments = _wrap_diff_body(body, body_limit)

    if kind == "-":
        g_style = "#9f5a60 on #1b1016"
        s_style = "bold #f87171 on #261319"
        c_style = "#7f4348 on #1b1016"
        sign = "− "
    elif kind == "+":
        g_style = "#4d8f73 on #0c1d18"
        s_style = "bold #34d399 on #0f261f"
        c_style = "#386b56 on #0c1d18"
        sign = "+ "
    else:
        g_style = "#475569"
        s_style = "#475569"
        c_style = "#334155"
        sign = "  "

    rows: List[Text] = []
    cont_pad = " " * (gutter_w * 2 + 1)
    for idx, seg in enumerate(segments):
        row = Text(no_wrap=True)
        if idx == 0:
            row.append(f"{o_str} {n_str} │ ", style=g_style)
            row.append(sign, style=s_style)
        else:
            row.append(f"{cont_pad} ↪ ", style=c_style)
            row.append("  ", style=s_style)
        row.append_text(seg)
        rows.append(row)
    return rows


def _sanitize_diff_text(text: str) -> str:
    """Expand tabs and neutralize raw CR/control bytes so diff rows align cleanly."""
    clean = text.replace("\r", "").expandtabs(4)
    return _CTRL_CHARS_RE.sub("·", clean)


def diff_stats(diff_text: str) -> Tuple[int, int, int]:
    """Return `(added, removed, hunks)` counts for unified, combined, or untracked diffs."""
    added = 0
    removed = 0
    hunks = 0
    in_combined = False
    for line in diff_text.splitlines():
        if _DIFF_COMBINED_HUNK_RE.match(line):
            hunks += 1
            in_combined = True
        elif _DIFF_HUNK_RE.match(line):
            hunks += 1
            in_combined = False
        elif line.startswith(("+++ ", "--- ", "=== ", "diff --git ", "index ")):
            in_combined = False
        elif in_combined:
            prefix = line[:2]
            if "+" in prefix and "-" not in prefix:
                added += 1
            elif "-" in prefix and "+" not in prefix:
                removed += 1
            elif "+" in prefix and "-" in prefix:
                added += 1
                removed += 1
        elif line.startswith("+") and not line.startswith("+++"):
            added += 1
        elif line.startswith("-") and not line.startswith("---"):
            removed += 1
    return added, removed, hunks


def classify_diff_kind(diff_text: str, status_code: str = "") -> str:
    """Return a short human label describing the kind of change in `diff_text`."""
    code = status_code.strip()
    if "U" in code or code in ("AA", "DD") or any(_DIFF_COMBINED_HUNK_RE.match(ln) for ln in diff_text.splitlines()):
        return "conflicto"
    if "=== BINARIO ===" in diff_text or "Binary files " in diff_text or "GIT binary patch" in diff_text:
        return "binario"
    if "=== SYMLINK ===" in diff_text or "120000" in diff_text:
        return "symlink"
    if "=== SUBMÓDULO ===" in diff_text or "Subproject commit " in diff_text:
        return "submódulo"
    if "=== ARCHIVO NUEVO (vacío) ===" in diff_text:
        return "nuevo vacío"
    if "=== ARCHIVO NUEVO (untracked) ===" in diff_text:
        return "nuevo"
    if "rename from " in diff_text or "R" in code:
        return "renombrado"
    if "copy from " in diff_text or "C" in code:
        return "copiado"
    if "deleted file mode " in diff_text or code == "D":
        return "eliminado"
    if "old mode " in diff_text and "new mode " in diff_text:
        return "permisos"
    return ""


def should_render_markdown_diff(rel_path: str, diff_text: str, project_root: Path) -> Optional[str]:
    """Return markdown doc text ONLY when `markdown_diff` is safe and meaningful, else None."""
    if not rel_path.lower().endswith(".md"):
        return None
    if "=== STAGED" in diff_text or "=== ARCHIVO NUEVO" in diff_text or "=== BINARIO" in diff_text:
        return None
    if "Binary files " in diff_text or "GIT binary patch" in diff_text:
        return None
    raw_lines = diff_text.splitlines()
    if any(_DIFF_COMBINED_HUNK_RE.match(ln) for ln in raw_lines):
        return None
    valid_hunks = [m for ln in raw_lines if (m := _DIFF_HUNK_RE.match(ln)) is not None and int(m.group(2)) > 0]
    if not valid_hunks:
        return None
    md_path = project_root / rel_path
    try:
        if not md_path.is_file() or md_path.is_symlink() or md_path.stat().st_size > _MAX_MD_DIFF_BYTES:
            return None
        return md_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def _render_inline_diff_pair(
    old_no: int,
    old_text: str,
    new_no: int,
    new_text: str,
    gutter_w: int,
    lexer: Any = None,
    max_width: Optional[int] = None,
) -> Tuple[List[Text], List[Text]]:
    """Render a paired deletion/addition with syntax colors, bounded intra-line highlights, and soft-wrap."""
    old_clean = _sanitize_diff_text(old_text)
    new_clean = _sanitize_diff_text(new_text)

    old_body = _syntax_body_text(old_clean, lexer, base_fg="#fca5a5", bg="#261319")
    new_body = _syntax_body_text(new_clean, lexer, base_fg="#a7f3d0", bg="#0f261f")

    if (
        len(old_clean) + len(new_clean) <= _MAX_INLINE_DIFF_CHARS
        and (old_clean.strip() or new_clean.strip())
    ):
        sm = difflib.SequenceMatcher(None, old_clean, new_clean)
        if sm.ratio() >= 0.35:
            for tag, i1, i2, j1, j2 in sm.get_opcodes():
                if tag == "replace":
                    old_body.stylize("bold #fee2e2 on #5c1d24", i1, i2)
                    new_body.stylize("bold #ecfdf5 on #14533c", j1, j2)
                elif tag == "delete":
                    old_body.stylize("bold #fee2e2 on #5c1d24", i1, i2)
                elif tag == "insert":
                    new_body.stylize("bold #ecfdf5 on #14533c", j1, j2)

    return (
        _compose_gutter_rows("-", old_no, None, old_body, gutter_w, max_width=max_width),
        _compose_gutter_rows("+", None, new_no, new_body, gutter_w, max_width=max_width),
    )


def _render_single_diff_line(
    kind: str,
    old_no: Optional[int],
    new_no: Optional[int],
    body: str,
    gutter_w: int,
    lexer: Any = None,
    max_width: Optional[int] = None,
) -> List[Text]:
    clean_body = _sanitize_diff_text(body)
    if kind == "-":
        styled = _syntax_body_text(clean_body, lexer, base_fg="#fca5a5", bg="#261319")
    elif kind == "+":
        styled = _syntax_body_text(clean_body, lexer, base_fg="#a7f3d0", bg="#0f261f")
    else:
        styled = _syntax_body_text(clean_body, lexer, base_fg="#cbd5e1", bg="")
    return _compose_gutter_rows(kind, old_no, new_no, styled, gutter_w, max_width=max_width)


def _render_diff_meta_line(line: str) -> Optional[Text]:
    """Style special Git metadata/section lines (staged, rename, mode, binary, submodule, truncation)."""
    if line.startswith("=== ") and line.endswith(" ==="):
        label = line.strip("= ").strip()
        color = "#f87171" if "BINARIO" in label else ("#34d399" if "NUEVO" in label else ("#fbbf24" if "UNSTAGED" in label else "#38bdf8"))
        t = Text(no_wrap=True)
        t.append(f"◆ {label}", style=f"bold {color} on #132036")
        return t
    if line.startswith(("rename from ", "rename to ", "copy from ", "copy to ", "similarity index ", "dissimilarity index ")):
        return Text(f"  ⇄ {_sanitize_diff_text(line)}", style="bold #38bdf8")
    if line.startswith(("old mode ", "new mode ", "new file mode ", "deleted file mode ")):
        return Text(f"  · {_sanitize_diff_text(line)}", style="#fbbf24")
    if line.startswith(("Binary files ", "GIT binary patch")):
        return Text(f"  ⬡ {_sanitize_diff_text(line)}", style="bold #f87171")
    if line.startswith("Subproject commit "):
        return Text(f"  ◈ {_sanitize_diff_text(line)}", style="bold #a78bfa")
    if line.startswith("... ("):
        return Text(f"  {_sanitize_diff_text(line)}", style="italic #94a3b8")
    return None


def format_diff_lines(
    diff_text: str,
    rel_path: str = "",
    max_width: Optional[int] = None,
) -> Iterable[Text]:
    """Render a resilient GitHub/Delta-style diff with syntax highlighting and gutter-aware soft-wrap."""
    raw_lines = diff_text.splitlines()
    if not raw_lines:
        yield Text("(sin cambios para mostrar)", style="#64748b")
        return

    lexer, _ = _resolve_lexer(rel_path)

    # 1. Untracked new text file preview -> render with green line-number gutter + syntax + soft-wrap
    if raw_lines[0] == "=== ARCHIVO NUEVO (untracked) ===":
        yield _render_diff_meta_line(raw_lines[0]) or Text(raw_lines[0], style="bold #34d399")
        body_lines = raw_lines[1:]
        gutter_w = max(3, len(str(max(1, len(body_lines)))))
        line_no = 1
        for ln in body_lines:
            if ln.startswith("... ("):
                yield Text(f"  {_sanitize_diff_text(ln)}", style="italic #94a3b8")
            elif ln.startswith("+"):
                for row in _render_single_diff_line("+", None, line_no, ln[1:], gutter_w, lexer=lexer, max_width=max_width):
                    yield row
                line_no += 1
            else:
                for row in _render_single_diff_line(" ", None, line_no, ln, gutter_w, lexer=lexer, max_width=max_width):
                    yield row
                line_no += 1
        return

    has_std_hunks = any(_DIFF_HUNK_RE.match(ln) for ln in raw_lines)
    has_combined = any(_DIFF_COMBINED_HUNK_RE.match(ln) for ln in raw_lines)

    if not has_std_hunks and not has_combined:
        for line in raw_lines:
            meta = _render_diff_meta_line(line)
            if meta is not None:
                yield meta
            elif line.startswith(("diff --git", "index ", "--- ", "+++ ")):
                continue
            elif line.startswith("+"):
                yield Text(_sanitize_diff_text(line), style="#a7f3d0 on #0f261f")
            elif line.startswith("-"):
                yield Text(_sanitize_diff_text(line), style="#fca5a5 on #261319")
            else:
                yield Text(_sanitize_diff_text(line), style="#cbd5e1")
        return

    # Compute gutter width from max line number present
    max_line = 99
    old_ln = 0
    new_ln = 0
    for line in raw_lines:
        m = _DIFF_HUNK_RE.match(line)
        if m:
            old_ln, new_ln = int(m.group(1)), int(m.group(2))
            max_line = max(max_line, old_ln, new_ln)
        elif line.startswith("-") and not line.startswith("---"):
            old_ln += 1
            max_line = max(max_line, old_ln)
        elif line.startswith("+") and not line.startswith("+++"):
            new_ln += 1
            max_line = max(max_line, new_ln)
        elif line.startswith(" "):
            old_ln += 1
            new_ln += 1
            max_line = max(max_line, old_ln, new_ln)
    gutter_w = max(3, len(str(max_line)))

    old_ln = 0
    new_ln = 0
    in_combined = False
    del_buf: List[Tuple[int, str]] = []
    add_buf: List[Tuple[int, str]] = []
    first_hunk = True

    def _flush_buffers() -> List[Text]:
        out: List[Text] = []
        if not del_buf and not add_buf:
            return out
        paired = min(len(del_buf), len(add_buf))
        rendered_new: List[Text] = []
        for idx in range(paired):
            old_rows, new_rows = _render_inline_diff_pair(
                del_buf[idx][0], del_buf[idx][1],
                add_buf[idx][0], add_buf[idx][1],
                gutter_w,
                lexer=lexer,
                max_width=max_width,
            )
            out.extend(old_rows)
            rendered_new.extend(new_rows)
        for o_no, o_txt in del_buf[paired:]:
            out.extend(_render_single_diff_line("-", o_no, None, o_txt, gutter_w, lexer=lexer, max_width=max_width))
        out.extend(rendered_new)
        for n_no, n_txt in add_buf[paired:]:
            out.extend(_render_single_diff_line("+", None, n_no, n_txt, gutter_w, lexer=lexer, max_width=max_width))
        del_buf.clear()
        add_buf.clear()
        return out

    for line in raw_lines:
        meta = _render_diff_meta_line(line)
        if meta is not None:
            for item in _flush_buffers():
                yield item
            if line.startswith("=== ") and not first_hunk:
                yield Text("")
            yield meta
            in_combined = False
            continue
        if line.startswith(("diff --git", "diff --cc", "index ", "--- ", "+++ ")):
            continue
        mc = _DIFF_COMBINED_HUNK_RE.match(line)
        if mc:
            for item in _flush_buffers():
                yield item
            if not first_hunk:
                yield Text("")
            first_hunk = False
            in_combined = True
            hdr = Text(no_wrap=True)
            hdr.append("! CONFLICTO ", style="bold #0b1120 on #fbbf24")
            hdr.append(f" {mc.group(2)}", style="bold #fbbf24 on #261b10")
            if mc.group(3).strip():
                hdr.append(f"  ·  {_sanitize_diff_text(mc.group(3).strip())}", style="#cbd5e1 on #261b10")
            yield hdr
            continue
        m = _DIFF_HUNK_RE.match(line)
        if m:
            for item in _flush_buffers():
                yield item
            if not first_hunk:
                yield Text("")
            first_hunk = False
            in_combined = False
            old_ln, new_ln = int(m.group(1)), int(m.group(2))
            ctx = _sanitize_diff_text(m.group(3).strip())
            hdr = Text(no_wrap=True)
            hdr.append(f"{'·' * gutter_w} {'·' * gutter_w} ╭─ ", style="#3b5270 on #142034")
            hdr.append(f"Línea {new_ln}", style="bold #d9b15f on #142034")
            if ctx:
                hdr.append(f"  ·  {ctx}", style="#8aa8cc on #142034")
            hdr.append(" ", style="on #142034")
            yield hdr
            continue
        if in_combined:
            prefix = line[:2]
            body = _sanitize_diff_text(line[2:] if len(line) >= 2 else "")
            if body.startswith(("<<<<<<<", "=======", ">>>>>>>")):
                yield Text(f" {prefix} │ {body}", style="bold #fbbf24 on #261b10", no_wrap=True)
            elif "+" in prefix and "-" not in prefix:
                yield Text(f" {prefix} │ {body}", style="#a7f3d0 on #0f261f", no_wrap=True)
            elif "-" in prefix and "+" not in prefix:
                yield Text(f" {prefix} │ {body}", style="#fca5a5 on #261319", no_wrap=True)
            elif "+" in prefix and "-" in prefix:
                yield Text(f" {prefix} │ {body}", style="bold #fde68a on #261b10", no_wrap=True)
            else:
                yield Text(f" {prefix} │ {body}", style="#cbd5e1", no_wrap=True)
            continue
        if line.startswith("-"):
            if add_buf:
                for item in _flush_buffers():
                    yield item
            del_buf.append((old_ln, line[1:]))
            old_ln += 1
        elif line.startswith("+"):
            add_buf.append((new_ln, line[1:]))
            new_ln += 1
        elif line.startswith(" "):
            for item in _flush_buffers():
                yield item
            for row in _render_single_diff_line(" ", old_ln, new_ln, line[1:], gutter_w, lexer=lexer, max_width=max_width):
                yield row
            old_ln += 1
            new_ln += 1
        elif line.startswith("\\"):
            for item in _flush_buffers():
                yield item
            yield Text(f"{' ' * (gutter_w * 2 + 2)}│ {line}", style="#64748b")

    for item in _flush_buffers():
        yield item


def format_git_commit_line(commit_line: str) -> Text:
    """Format `hash subject` cleanly without noisy wrapping."""
    sha, _, msg = commit_line.partition(" ")
    t = Text(no_wrap=True, overflow="ellipsis")
    t.append(sha, style="bold #d9b15f")
    t.append("  ", style="#475569")
    m = _COMMIT_PREFIX_RE.match(msg)
    if m:
        t.append(m.group(1) + " ", style="#8aa8cc")
        t.append(m.group(2), style="#cbd5e1")
    else:
        t.append(msg, style="#cbd5e1")
    return t


_OUTPUT_RULES = (
    (re.compile(r"[╭╮╰╯│]|─{2,}"), "#2f4058"),
    (re.compile(r"^\s*(▶|\$) .*"), "bold #d9b15f"),
    (re.compile(r"^(Ran \d+ tests?.*|=+ .* =+)$"), "#8aa8cc"),
    (re.compile(r"[✓√✔]|\bPASSED\b|\bpassed\b|\bOK\b|exitoso|All checks passed!?"), "bold #34d399"),
    (re.compile(r"[✗×✘]|\bFAILED\b|\bFAIL\b|\bERROR\b|\bfailed\b|Traceback.*"), "bold #c46a6a"),
    (re.compile(r"\bSKIPPED\b|\bWARN(ING)?\b"), "#d9b15f"),
)
_RULE_LINE_RE = re.compile(r"^[\s.\-=─_]+$")


def format_output_line(line: str) -> Text:
    """Terminal output line for the TUI: keep real ANSI colors, else color by meaning."""
    text = Text.from_ansi(line)
    if text.spans or not text.plain.strip():
        return text
    if _RULE_LINE_RE.match(text.plain):
        text.stylize("#2f4058")
        return text
    text.stylize("#cbd5e1")
    for pattern, style in _OUTPUT_RULES:
        text.highlight_regex(pattern, style)
    return text


_HUNK_RE = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)")


def _mark_md_line(tag: str, text: str) -> str:
    """Mark an added (+) / removed (-) markdown line without breaking table syntax."""
    if tag == " " or not text.strip() or set(text.strip()) <= set("|-: "):
        return text
    if text.lstrip().startswith("|"):
        cells = text.strip().strip("|").split("|")
        if tag == "-":
            cells = [f"~~{c.strip()}~~" if c.strip() else c for c in cells]
        cells[0] = ("**+** " if tag == "+" else "**−** ") + cells[0].strip()
        return "| " + " | ".join(c.strip() for c in cells) + " |"
    if tag == "-":
        return f"~~{text.strip()}~~"
    hashes = re.match(r"^#+\s+", text)
    if hashes:
        return hashes.group(0) + "**+** " + text[hashes.end():]
    return "**+** " + text


def markdown_diff(diff_text: str, doc_text: str) -> str:
    """Turn a unified diff of a .md file into renderable markdown safely.

    Each hunk keeps its context; added lines get a bold `+`, removed lines are
    struck through, fenced code blocks stay intact, and out-of-bounds table
    lookups are guarded against IndexError.
    """
    doc = doc_text.splitlines()
    hunks: list = []
    for raw in diff_text.splitlines():
        m = _HUNK_RE.match(raw)
        if m:
            hunks.append((int(m.group(1)), []))
        elif hunks and raw[:1] in ("+", "-", " ") and not raw.startswith(("+++", "---")):
            hunks[-1][1].append((raw[:1], raw[1:]))
    blocks = []
    for start, lines in hunks:
        in_fence = False
        # Detect if the hunk begins inside a fenced code block in `doc`
        safe_before = max(0, min(start - 1, len(doc)))
        for prev_ln in doc[:safe_before]:
            if prev_ln.lstrip().startswith(("```", "~~~")):
                in_fence = not in_fence

        md: List[str] = []
        opened_in_fence = in_fence
        if opened_in_fence:
            md.append("```")
        for tag, text in lines:
            stripped = text.lstrip()
            if stripped.startswith(("```", "~~~")):
                in_fence = not in_fence
                md.append(text)
            elif in_fence:
                prefix = "+ " if tag == "+" else ("- " if tag == "-" else "  ")
                md.append(prefix + text)
            else:
                md.append(_mark_md_line(tag, text))
        if in_fence:
            md.append("```")

        if not opened_in_fence and lines and lines[0][1].lstrip().startswith("|") and doc and 1 <= start <= len(doc):
            top = start - 1  # 0-based index of the hunk's first new-side line
            while top > 0 and doc[top - 1].lstrip().startswith("|"):
                top -= 1
            prefix = doc[top:start - 1] if start - 1 - top <= 2 else doc[top:top + 2]
            md = prefix + md
        blocks.append(f"*Línea {start}*\n\n" + "\n".join(md))
    return "\n\n---\n\n".join(blocks) or "*(sin cambios)*"


def format_session_age(updated_at: float) -> str:
    if not updated_at:
        return "-"
    delta = max(0, int(dt.datetime.now().timestamp() - updated_at))
    if delta < 60:
        return f"hace {delta}s"
    if delta < 3600:
        return f"hace {delta // 60}m"
    return f"hace {delta // 3600}h"


_SPARK_BLOCKS = "▁▂▃▄▅▆▇█"


def sparkline_text(samples: Sequence[int], width: int = 24) -> Text:
    """Render a DASS-harmonized sparkline colored by burst height (sage -> ochre -> terracotta)."""
    t = Text(no_wrap=True)
    padded = ([0] * max(0, width - len(samples))) + list(samples[-width:])
    peak = max(padded) if padded else 0
    for val in padded:
        if peak <= 0 or val <= 0:
            t.append("▁", style="#1e2f48")
        else:
            ratio = val / peak
            idx = min(len(_SPARK_BLOCKS) - 1, int(round(ratio * (len(_SPARK_BLOCKS) - 1))))
            color = "#c46a6a" if ratio >= 0.8 else ("#d9b15f" if ratio >= 0.45 else "#5ec49b")
            t.append(_SPARK_BLOCKS[idx], style=color)
    return t


def format_pulse_and_distribution(
    snap: TelemetrySnapshot,
    pulse_samples: Sequence[int],
    inner_width: int = 44,
) -> Text:
    """ServerHub/macmon telemetry widget harmonized with the four DASS brand bars."""
    label_w = 11
    t = Text(no_wrap=True, overflow="ellipsis")

    recent_burst = pulse_samples[-1] if pulse_samples else 0
    t.append("● " if recent_burst else "○ ", style="bold #5ec49b" if recent_burst else "#64748b")
    t.append("Actividad ", style="bold #cbd5e1")
    t.append_text(sparkline_text(pulse_samples, width=min(24, max(10, inner_width - 22))))
    t.append(f"  {recent_burst} ev/s\n", style="bold #d9b15f" if recent_burst else "#64748b")

    # Table header + underline in DASS gold
    name_w = max(9, min(15, inner_width - 21))
    bar_w = max(8, min(14, inner_width - name_w - 11))
    t.append(f"{'Métrica':<{name_w}} {'Uso':<{bar_w}} {'Total':>7}\n", style="bold #d9b15f")
    t.append("─" * min(inner_width, name_w + bar_w + 9) + "\n", style="#1e2f48")

    # Tool distribution across detected sessions
    tool_counts: Counter = Counter()
    for sess in snap.sessions:
        for act in sess.activities:
            tool_name = act.summary.split(":", 1)[0].strip()
            if tool_name:
                tool_counts[tool_name] += 1

    top = tool_counts.most_common(3)
    if top:
        total_calls = max(1, sum(tool_counts.values()))
        for idx, (name, count) in enumerate(top):
            ratio = count / total_calls
            bar_color = _BRAND_LIGHT[idx % len(_BRAND_LIGHT)]
            t.append(f"{_clip(name, name_w):<{name_w}} ", style="#e2e8f0")
            t.append_text(semantic_bar(ratio, width=bar_w, fixed_color=bar_color))
            t.append(f" {int(round(ratio * 100)):>3}% ({count})\n", style="bold #cbd5e1")
    else:
        for placeholder in ("Lectura", "Terminal", "Edición"):
            t.append(f"{placeholder:<{name_w}} ", style="#64748b")
            t.append_text(semantic_bar(0.0, width=bar_w))
            t.append("   0%\n", style="#475569")

    # Footer row (ServerHub style: Gotchas + Top Token Spend)
    sev_counts = Counter(g["severity"].lower() for g in snap.gotchas)
    hi_n = sev_counts.get("critical", 0) + sev_counts.get("high", 0)
    t.append("Gotchas: ", style="#94a3b8")
    t.append(f"{hi_n} hi", style="bold #f87171" if hi_n else "#34d399")
    t.append(f"/{len(snap.gotchas)}  ·  ", style="#64748b")
    if snap.tokens.by_category:
        top_cat = snap.tokens.by_category[0]
        total_b = max(1, snap.tokens.input_tokens + snap.tokens.output_tokens)
        pct = int(round((top_cat.total_tokens / total_b) * 100))
        t.append(f"Top: {_clip(top_cat.name, max(8, inner_width - label_w - 18))} {pct}%", style="bold #d9b15f")
    else:
        t.append("Tokens: 0", style="#64748b")
    return t


AGENT_COLORS = {"claude-code": "#d9b15f", "antigravity": "#8aa8cc", "tui-runner": "#9aa59c"}
_AGENT_BADGES = {"claude-code": "CC", "antigravity": "AG", "tui-runner": "TUI"}
_STATUS_LOOK = {
    "pending": ("!", "bold #fbbf24"),
    "partial": ("▲", "bold #fbbf24"),
    "running": ("▸", "bold #d9b15f"), "in_progress": ("▸", "bold #d9b15f"),
    "busy": ("▸", "bold #d9b15f"), "active": ("▸", "bold #d9b15f"),
    "queued": ("◌", "#64748b"),
    "recent": ("●", "#8aa8cc"), "idle": ("○", "#64748b"),
    "finished": ("✓", "#34d399"), "completed": ("✓", "#34d399"), "done": ("✓", "#34d399"),
    "failed": ("✗", "bold #c46a6a"), "error": ("✗", "bold #c46a6a"),
}


def agent_badge(agent: str) -> Text:
    """Short colored tag for the agent/tool that owns a session or task."""
    return Text(_AGENT_BADGES.get(agent, agent[:3].upper()), style=f"bold {AGENT_COLORS.get(agent, '#cbd5e1')}")


def status_text(status: str) -> Text:
    icon, style = _STATUS_LOOK.get(status, ("·", "#94a3b8"))
    return Text(f"{icon} {status}", style=style)


def status_icon_text(status: str) -> Text:
    """Compact single-glyph colored status indicator for narrow tables (e.g. Tasks)."""
    icon, style = _STATUS_LOOK.get(status, ("·", "#94a3b8"))
    return Text(icon, style=style)


def compact_age(updated_at: float) -> str:
    return format_session_age(updated_at).replace("hace ", "")


def format_duration_compact(seconds: float) -> str:
    secs = max(0, int(round(seconds)))
    if secs < 60:
        return f"{secs}s"
    if secs < 3600:
        mins, rem = divmod(secs, 60)
        return f"{mins}m{rem:02d}s" if rem else f"{mins}m"
    hrs, rem = divmod(secs, 3600)
    return f"{hrs}h{rem // 60:02d}m"


def format_task_datetime(started_at: float, updated_at: float = 0.0) -> str:
    """Format execution datetime `YYYY-MM-DD HH:MM:SS` plus duration or relative age (`CA-2`)."""
    anchor = started_at if started_at > 0 else updated_at
    if anchor <= 0:
        return "-"
    dt_str = dt.datetime.fromtimestamp(anchor).strftime("%Y-%m-%d %H:%M:%S")
    if started_at > 0 and updated_at > started_at:
        dur = format_duration_compact(updated_at - started_at)
        return f"{dt_str} ({dur})"
    age = compact_age(anchor)
    return f"{dt_str} ({age})" if age != "-" else dt_str


def format_task_time_compact(started_at: float, updated_at: float = 0.0) -> str:
    """Compact time cell for the Tasks table (`HH:MM · dur` or `HH:MM` / age)."""
    anchor = started_at if started_at > 0 else updated_at
    if anchor <= 0:
        return "-"
    hhmm = dt.datetime.fromtimestamp(anchor).strftime("%H:%M")
    if started_at > 0 and updated_at > started_at:
        return f"{hhmm} · {format_duration_compact(updated_at - started_at)}"
    age = compact_age(anchor)
    return f"{hhmm} ({age})" if age != "-" else hhmm


def format_task_log_header(task: AgentTaskInfo) -> str:
    """Build the border title for the task log panel with start → end and duration (`CA-2`)."""
    start_ts = task.started_at if task.started_at > 0 else task.updated_at
    end_ts = task.updated_at if task.updated_at >= start_ts else start_ts
    if start_ts <= 0:
        return f"Log · {task.agent}:{task.id} ({task.status})"
    start_s = dt.datetime.fromtimestamp(start_ts).strftime("%Y-%m-%d %H:%M:%S")
    end_s = dt.datetime.fromtimestamp(end_ts).strftime("%H:%M:%S")
    dur_s = format_duration_compact(task.duration_seconds)
    return f"Log · {task.agent}:{task.id} ({task.status}) · {start_s} → {end_s} ({dur_s})"


def format_activity_row(item) -> Text:
    """Timeline row: `HH:MM  Tool  argument`, tool in gold, argument muted."""
    tool, _, arg = item.summary.partition(":")
    row = Text(no_wrap=False)
    row.append(f"{item.timestamp[:5]}  ", style="#64748b")
    row.append(tool.strip(), style="bold #d9b15f")
    if arg.strip():
        row.append(f"  {arg.strip()}", style="#cbd5e1")
    return row


def format_session_detail_summary(
    sess: Optional[AgentSessionInfo],
    voice_enabled: bool = False,
    compact: bool = False,
) -> Text:
    t = Text()
    if sess is None:
        t.append("Selecciona una sesión para inspeccionar su actividad o enviar un prompt.", style="#64748b")
        return t
    t.append_text(agent_badge(sess.tool))
    t.append(f"  {sess.title}", style="bold #f8fafc")
    if sess.voice_active or voice_enabled:
        t.append("   [VOZ ACTIVA]", style="bold #34d399")
    if compact:
        t.append("   ", style="#475569")
        t.append_text(status_text(sess.status))
        t.append(f"   {sess.session_id[:8]}", style="#64748b")
        if sess.workflows:
            t.append(f" · wf:{len(sess.workflows)}", style="#8aa8cc")
        if sess.subagents:
            t.append(f" · sub:{len(sess.subagents)}", style="#c46a6a")
        if sess.touched_files:
            t.append(f" · arch:{len(sess.touched_files)}", style="#9aa59c")
        if sess.status == "pending" or sess.pending_reason:
            reason = sess.pending_reason or "Esperando acción del usuario"
            t.append(f"\n! PENDING: {reason}", style="bold #fbbf24")
        return t
    t.append("\n")
    t.append_text(status_text(sess.status))
    t.append(f"   {sess.session_id[:8]}", style="#64748b")
    if sess.meta:
        t.append(f"   {sess.meta}", style="#8aa8cc")
    if sess.status == "pending" or sess.pending_reason:
        reason = sess.pending_reason or "Esperando aprobación o respuesta del usuario"
        t.append("\n! PENDING   ", style="bold #fbbf24")
        t.append(reason, style="bold #fde68a")
    if sess.workflows:
        t.append("\nWorkflows   ", style="bold #94a3b8")
        t.append(" · ".join(sess.workflows[:6]), style="#38bdf8")
    if sess.subagents:
        t.append("\nSubagentes  ", style="bold #94a3b8")
        t.append(", ".join(sess.subagents[:6]), style="#c46a6a")
    if sess.touched_files:
        t.append("\nArchivos    ", style="bold #94a3b8")
        shown = ", ".join(sess.touched_files[:6])
        if len(sess.touched_files) > 6:
            shown += f" (+{len(sess.touched_files) - 6} más)"
        t.append(shown, style="#9aa59c")
    if sess.recent_tools:
        t.append("\nTools       ", style="bold #94a3b8")
        t.append(" · ".join(sess.recent_tools[:10]), style="#d9b15f")
    return t


def _clean_workflow_name(title: str) -> str:
    raw = (title or "").strip()
    for prefix in ("Workflow:", "workflow:", "run_workflow:"):
        if raw.startswith(prefix):
            return raw[len(prefix):].strip()
    return raw


def workflow_phase_bar(phases: Sequence[WorkflowPhaseInfo], max_blocks: int = 12) -> Text:
    """Segmented per-phase status bar (`▰` colored for active/done/failed phases, `▱` for pending)."""
    bar = Text(no_wrap=True)
    if not phases:
        return bar
    shown = list(phases[:max_blocks])
    for ph in shown:
        st = (ph.status or "pending").lower()
        if st in ("done", "completed", "finished"):
            bar.append("▰", style="#34d399")
        elif st in ("running", "in_progress"):
            bar.append("▰", style="bold #d9b15f")
        elif st == "partial":
            bar.append("▰", style="bold #fbbf24")
        elif st in ("failed", "error"):
            bar.append("▰", style="bold #c46a6a")
        else:
            bar.append("▱", style="#2b3c54")
    if len(phases) > max_blocks:
        bar.append(f"+{len(phases) - max_blocks}", style="#64748b")
    return bar


def format_task_row_cells(task: AgentTaskInfo, max_title: int = 18) -> Tuple[Text, Text, Text]:
    """Render `(title_cell, status_cell, time_cell)` for `#agents-tasks-table` with semantic kind icons."""
    title_cell = Text(no_wrap=True, overflow="ellipsis")
    raw = re.sub(r"\.log$", "", (task.title or task.id).strip())
    if task.kind == "workflow":
        clean_nm = _clean_workflow_name(raw) or task.id
        title_cell.append("◈ ", style="bold #a78bfa")
        title_cell.append(_clip(clean_nm, max_title), style="bold #f8fafc")
    elif task.kind == "subagent":
        role_sep = raw.split(":", 1)[1].strip() if ":" in raw else raw
        title_cell.append("◆ ", style="bold #c46a6a")
        title_cell.append(_clip(role_sep, max_title), style="#e2e8f0")
    elif task.kind == "cron":
        clean_c = re.sub(r"^(?:cron|schedule):\s*", "", raw, flags=re.IGNORECASE)
        title_cell.append("⟳ ", style="bold #d9b15f")
        title_cell.append(_clip(clean_c, max_title), style="#cbd5e1")
    elif task.kind == "output":
        clean_o = re.sub(r"^output:\s*", "", raw, flags=re.IGNORECASE)
        title_cell.append("· ", style="#475569")
        title_cell.append(_clip(f"out:{clean_o}", max_title), style="#64748b")
    else:
        title_cell.append("▸ ", style="#8aa8cc")
        title_cell.append(_clip(raw, max_title), style="#cbd5e1")

    st_cell = status_icon_text(task.status)
    anchor = task.started_at if task.started_at > 0 else task.updated_at
    if task.started_at > 0 and (task.updated_at - task.started_at) >= 1.0:
        t_str = format_duration_compact(task.updated_at - task.started_at)
    elif anchor > 0:
        t_str = dt.datetime.fromtimestamp(anchor).strftime("%H:%M")
    else:
        t_str = "-"
    return title_cell, st_cell, Text(t_str, style="#94a3b8", no_wrap=True)


def _status_pill(status: str) -> Text:
    st = (status or "").lower()
    if st in ("finished", "completed", "done"):
        return Text(" ✓ COMPLETED ", style="bold #06120e on #34d399")
    if st in ("running", "in_progress", "active"):
        return Text(" ▸ RUNNING ", style="bold #0b1120 on #d9b15f")
    if st == "partial":
        return Text(" ▲ PARTIAL ", style="bold #0b1120 on #fbbf24")
    if st in ("failed", "error"):
        return Text(" ✗ FAILED ", style="bold #fee2e2 on #991b1b")
    return Text(f" {status.upper() or 'IDLE'} ", style="bold #cbd5e1 on #1e293b")


def format_task_detail_lines(task: AgentTaskInfo, width: int = 60) -> List[Text]:
    """Render structured multi-line detail for a selected Workflow, Subagent, or Task."""
    w = max(28, width)
    out: List[Text] = []

    if task.kind == "workflow":
        wf_name = _clean_workflow_name(task.title or task.id)
        hdr = Text(no_wrap=False)
        hdr.append("◈ WORKFLOW · ", style="bold #a78bfa")
        hdr.append(f"{wf_name}  ", style="bold #f8fafc")
        hdr.append_text(_status_pill(task.status))
        out.append(hdr)

        metrics = Text(no_wrap=False)
        dur = format_duration_compact(task.duration_seconds) if task.duration_seconds > 0 else "-"
        metrics.append(f"⏱ {dur}", style="bold #d9b15f")
        if task.phases:
            done_ph = sum(1 for p in task.phases if p.status in ("done", "completed", "finished"))
            metrics.append(f"  ·  ◆ {done_ph}/{len(task.phases)} fases", style="#8aa8cc")
        if task.subagents:
            done_ag = sum(1 for a in task.subagents if a.state in ("done", "completed", "finished"))
            metrics.append(f"  ·  ● {done_ag}/{len(task.subagents)} ag", style="#c46a6a")
        if task.tool_calls > 0:
            metrics.append(f"  ·  ⚡ {task.tool_calls} tools", style="#cbd5e1")
        if task.total_tokens > 0:
            metrics.append(f"  ·  ◈ {format_tokens_compact(task.total_tokens)} tok", style="bold #34d399")
        if task.model:
            metrics.append(f"  ·  {task.model}", style="#64748b")
        out.append(metrics)

        if task.summary:
            out.append(Text(_clip(task.summary, max(w * 2, 90)), style="#cbd5e1"))

        if task.error:
            err_t = Text(no_wrap=False)
            err_t.append("✗ Error: ", style="bold #f87171")
            err_t.append(task.error, style="#fca5a5")
            out.append(err_t)

        if task.phases:
            ribbon = Text(no_wrap=False)
            ribbon.append_text(workflow_phase_bar(task.phases, max_blocks=16))
            ribbon.append("  ", style="#475569")
            for idx, ph in enumerate(task.phases):
                if idx > 0:
                    ribbon.append(" ──► ", style="#475569")
                p_icon, p_style = _STATUS_LOOK.get(ph.status, ("·", "#64748b"))
                ag_cnt = f"({len(ph.agents)})" if ph.agents else ""
                ribbon.append(f"[{p_icon} {ph.title}{ag_cnt}]", style=p_style)
            out.append(ribbon)
            out.append(Text("─" * min(w, 72), style="#1f2b3b"))

            for ph in task.phases:
                p_icon, p_style = _STATUS_LOOK.get(ph.status, ("·", "#64748b"))
                ph_hdr = Text(no_wrap=False)
                ph_hdr.append(f"{p_icon} Fase {ph.index} · {ph.title}", style=f"bold {p_style.replace('bold ', '')}")
                if ph.detail:
                    ph_hdr.append(f" — {_clip(ph.detail, max(24, w - 18))}", style="#94a3b8")
                out.append(ph_hdr)

                for ag_idx, ag in enumerate(ph.agents):
                    is_last_ag = ag_idx == len(ph.agents) - 1
                    branch = "  ╰─ " if is_last_ag else "  ├─ "
                    a_icon, a_style = _STATUS_LOOK.get(ag.state, ("·", "#94a3b8"))
                    ag_row = Text(no_wrap=False)
                    ag_row.append(branch, style="#2f4058")
                    ag_row.append(f"{a_icon} ", style=a_style)
                    ag_row.append(f"{ag.label}", style="bold #f8fafc" if ag.state != "error" else "bold #fca5a5")
                    meta_bits: List[str] = []
                    if ag.duration_seconds > 0:
                        meta_bits.append(format_duration_compact(ag.duration_seconds))
                    if ag.tokens > 0:
                        meta_bits.append(f"{format_tokens_compact(ag.tokens)} tok")
                    if ag.tool_calls > 0:
                        meta_bits.append(f"{ag.tool_calls} tools")
                    if ag.last_tool and ag.state == "running":
                        meta_bits.append(f"▸ {ag.last_tool}")
                    if meta_bits:
                        ag_row.append(f"  ({' · '.join(meta_bits)})", style="#8aa8cc")
                    if ag.summary and w > 42:
                        sum_style = "#fca5a5" if ag.state == "error" else "#cbd5e1"
                        ag_row.append(f" │ {_clip(ag.summary, max(24, w - 34))}", style=sum_style)
                    out.append(ag_row)
                    if ag.summary and w <= 42:
                        sub_s = Text(no_wrap=True, overflow="ellipsis")
                        sub_s.append("     │ " if is_last_ag else "  │  │ ", style="#2f4058")
                        sub_s.append(_clip(ag.summary, max(18, w - 8)), style="#fca5a5" if ag.state == "error" else "#94a3b8")
                        out.append(sub_s)

        filtered_detail_logs = [
            lg for lg in task.logs
            if not (task.error and "failed:" in lg.lower() and task.error[:24].lower() in lg.lower())
        ]
        if filtered_detail_logs:
            out.append(Text("─" * min(w, 72), style="#1f2b3b"))
            for lg in filtered_detail_logs:
                lg_t = Text(no_wrap=False)
                lg_t.append("• ", style="bold #d9b15f")
                lg_t.append(lg, style="#e2e8f0")
                out.append(lg_t)

        if not task.phases and not task.logs and task.tail_lines:
            for ln in task.tail_lines:
                out.append(format_output_line(ln))
        return out

    if task.kind == "subagent":
        hdr = Text(no_wrap=False)
        hdr.append("◆ SUBAGENTE · ", style="bold #c46a6a")
        hdr.append(f"{task.title or task.id}  ", style="bold #f8fafc")
        hdr.append_text(status_text(task.status))
        if task.duration_seconds > 0:
            hdr.append(f"  ·  ⏱ {format_duration_compact(task.duration_seconds)}", style="#d9b15f")
        if task.tool_calls > 0:
            hdr.append(f"  ·  ⚡ {task.tool_calls} tools", style="#8aa8cc")
        if task.model:
            hdr.append(f"  ·  {task.model}", style="#64748b")
        out.append(hdr)
        out.append(Text("─" * min(w, 72), style="#1f2b3b"))
        for ln in task.tail_lines:
            out.append(format_output_line(ln))
        return out

    return [format_output_line(ln) for ln in task.tail_lines] or [Text("(sin salida)", style="#64748b")]


def format_subagent_graph(
    sess: Optional[AgentSessionInfo],
    all_sessions: Sequence[AgentSessionInfo] = (),
    all_tasks: Sequence[AgentTaskInfo] = (),
    expanded: bool = False,
    width: int = 32,
) -> Text:
    """Render topology of workflows, phases, parallel subagents, and inter-agent messages (`CA-8`).

    - `expanded=False`: Crisp narrow tree (~30-34 cols), zero clipped status labels.
    - `expanded=True`: Full-width studio Blueprint for Center Canvas (`g`), idle PTY preview, and `ZoomScreen` (`z`).
    """
    out = Text(no_wrap=True, overflow="ellipsis")
    if sess is None:
        out.append("Selecciona una sesión en la tabla izquierda para visualizar sus workflows y subagentes.", style="#64748b")
        return out

    w = max(26, width)

    # Collect session-scoped workflow & subagent tasks without cross-session leakage
    sess_tasks: List[AgentTaskInfo] = [
        tk for tk in all_tasks if tk.session_id == sess.session_id and tk.kind in ("workflow", "subagent")
    ]
    for tk in getattr(sess, "tasks", ()) or ():
        if tk.kind in ("workflow", "subagent") and all(tk.id != x.id for x in sess_tasks):
            sess_tasks.append(tk)

    wf_tasks: List[AgentTaskInfo] = [tk for tk in sess_tasks if tk.kind == "workflow"]
    sub_tasks: List[AgentTaskInfo] = [tk for tk in sess_tasks if tk.kind == "subagent"]

    # Include inline workflow names declared on `sess.workflows` that have no `AgentTaskInfo` yet
    known_wf_names = {_clean_workflow_name(tk.title).lower() for tk in wf_tasks}
    skill_items: List[str] = []
    for raw_wf in sess.workflows:
        clean_w = raw_wf.strip()
        if not clean_w:
            continue
        low_w = clean_w.lower()
        if low_w.startswith(("workflow:", "run_workflow:")):
            w_only = _clean_workflow_name(clean_w)
            if w_only.lower() != "workflow" and w_only.lower() not in known_wf_names:
                known_wf_names.add(w_only.lower())
                wf_tasks.append(
                    AgentTaskInfo(
                        id=f"inline-{w_only}",
                        agent=sess.tool,
                        status="running" if sess.status in ("running", "active") else "finished",
                        title=f"Workflow: {w_only}",
                        session_id=sess.session_id,
                        kind="workflow",
                    )
                )
        else:
            skill_items.append(clean_w)

    # Build deduplicated standalone subagent nodes (excluding workflow items!)
    nodes: List[Dict[str, Any]] = []
    seen_names: set = set()
    for tk in sub_tasks:
        raw_title = tk.title or tk.id
        role_name = raw_title.split(":", 1)[1].strip() if ":" in raw_title else raw_title
        key_l = role_name.lower()
        if key_l in seen_names:
            continue
        seen_names.add(key_l)
        seen_names.add(raw_title.lower())
        detail = tk.summary or (tk.tail_lines[-1] if tk.tail_lines else "")
        if detail.startswith("[") and "]" in detail and len(tk.tail_lines) > 1:
            detail = tk.tail_lines[-1]
        if detail.strip().lower() in (key_l, raw_title.lower()):
            detail = ""  # same as title: drop the echo line
        nodes.append(
            {
                "name": role_name,
                "agent_type": tk.agent_type or "subagent",
                "status": tk.status,
                "dur": format_duration_compact(tk.duration_seconds) if tk.duration_seconds > 0 else "",
                "tools": tk.tool_calls,
                "model": tk.model,
                "detail": detail,
            }
        )

    for sub_name in sess.subagents:
        clean_sub = sub_name.strip()
        if not clean_sub:
            continue
        role_only = clean_sub.split(":", 1)[1].strip() if ":" in clean_sub else clean_sub
        if clean_sub.lower() in seen_names or role_only.lower() in seen_names:
            continue
        seen_names.add(clean_sub.lower())
        seen_names.add(role_only.lower())
        nodes.append(
            {
                "name": clean_sub,
                "agent_type": "subagent",
                "status": "active" if sess.status in ("running", "active") else "finished",
                "dur": "",
                "tools": 0,
                "model": "",
                "detail": "",
            }
        )

    # Extract inter-agent interactions (invoke_subagent / send_message / recv_message / SendMessage / swarm)
    interactions: List[Tuple[str, str, str]] = []
    for act in sess.activities:
        summ = act.summary.strip()
        low = summ.lower()
        if low.startswith("recv_message"):
            interactions.append((act.timestamp[:8], "recv", summ))
        elif low.startswith(("send_message", "sendmessage", "swarm:")):
            interactions.append((act.timestamp[:8], "msg", summ))
        elif low.startswith(("subagent:", "agent:", "task:", "run_workflow:", "workflow:")):
            interactions.append((act.timestamp[:8], "spawn", summ))

    # ── EXPANDED STUDIO BLUEPRINT (`expanded=True`) ─────────────────────────────
    if expanded:
        if wf_tasks:
            total_wf_ag = sum(len(wt.subagents) for wt in wf_tasks)
            hdr_lbl = f"◈ WORKFLOWS ({len(wf_tasks)})" + (f" · {total_wf_ag} subagentes orquestados" if total_wf_ag else "")
            out.append(hdr_lbl + "\n", style="bold #a78bfa")

            for w_idx, wt in enumerate(wf_tasks):
                if w_idx > 0:
                    out.append("\n")
                wname = _clean_workflow_name(wt.title or wt.id)
                dur_s = format_duration_compact(wt.duration_seconds) if wt.duration_seconds > 0 else ""

                out.append("╭─ ", style="#3b5270")
                out.append(f"◈ {wname}  ", style="bold #f8fafc")
                out.append_text(_status_pill(wt.status))
                out.append("\n")

                meta_parts: List[str] = []
                if dur_s:
                    meta_parts.append(f"⏱ {dur_s}")
                if wt.phases:
                    done_p = sum(1 for p in wt.phases if p.status in ("done", "completed", "finished"))
                    meta_parts.append(f"◆ {done_p}/{len(wt.phases)} fases")
                if wt.subagents:
                    meta_parts.append(f"● {len(wt.subagents)} ag")
                if wt.tool_calls > 0:
                    meta_parts.append(f"⚡ {wt.tool_calls} tools")
                if wt.total_tokens > 0:
                    meta_parts.append(f"◈ {format_tokens_compact(wt.total_tokens)} tok")
                if meta_parts:
                    out.append("│  ", style="#3b5270")
                    out.append("  ·  ".join(meta_parts) + "\n", style="#8aa8cc")

                if wt.summary:
                    out.append("│  ", style="#3b5270")
                    out.append(_clip(wt.summary, max(44, w - 5)) + "\n", style="#cbd5e1")

                if wt.error:
                    out.append("│  ", style="#3b5270")
                    out.append("✗ ", style="bold #f87171")
                    out.append(_clip(wt.error, max(44, w - 7)) + "\n", style="bold #fca5a5")

                filtered_logs = [
                    lg for lg in wt.logs
                    if not (wt.error and "failed:" in lg.lower() and wt.error[:24].lower() in lg.lower())
                ]
                has_logs = bool(filtered_logs)
                if wt.phases:
                    out.append("│  ", style="#3b5270")
                    out.append_text(workflow_phase_bar(wt.phases, max_blocks=16))
                    out.append("  ", style="#475569")
                    for p_i, ph in enumerate(wt.phases):
                        if p_i > 0:
                            out.append(" ─► ", style="#475569")
                        p_ic, p_st = _STATUS_LOOK.get(ph.status, ("·", "#64748b"))
                        cnt_s = f"({len(ph.agents)})" if ph.agents else ""
                        out.append(f"[{p_ic} {ph.index}·{ph.title}{cnt_s}]", style=p_st)
                    out.append("\n")

                    for p_i, ph in enumerate(wt.phases):
                        is_last_ph = (p_i == len(wt.phases) - 1) and not has_logs
                        p_branch = "╰─ " if is_last_ph else "├─ "
                        p_pipe = "   " if is_last_ph else "│  "
                        p_ic, p_st = _STATUS_LOOK.get(ph.status, ("·", "#64748b"))

                        out.append(p_branch, style="#3b5270")
                        out.append(f"{p_ic} Fase {ph.index}: {ph.title}", style=f"bold {p_st.replace('bold ', '')}")
                        if ph.detail:
                            out.append(f" — {_clip(ph.detail, max(30, w - 26))}", style="#94a3b8")
                        out.append("\n")

                        shown_agents = ph.agents[:8]
                        for a_i, ag in enumerate(shown_agents):
                            is_last_ag = (a_i == len(shown_agents) - 1) and len(ph.agents) <= len(shown_agents)
                            a_br = "╰─ " if is_last_ag else "├─ "
                            a_ic, a_st = _STATUS_LOOK.get(ag.state, ("·", "#94a3b8"))
                            out.append(p_pipe, style="#3b5270")
                            out.append(a_br, style="#2f4058")
                            out.append(f"{a_ic} ", style=a_st)
                            lbl_w = 13 if w < 64 else (16 if w < 78 else 20)
                            out.append(f"{_clip(ag.label, lbl_w):<{lbl_w}}", style="bold #f8fafc" if ag.state != "error" else "bold #fca5a5")
                            ag_bits: List[str] = []
                            if ag.duration_seconds > 0:
                                ag_bits.append(format_duration_compact(ag.duration_seconds))
                            if ag.tokens > 0:
                                ag_bits.append(format_tokens_compact(ag.tokens))
                            if ag.tool_calls > 0:
                                ag_bits.append(f"{ag.tool_calls}t")
                            if ag.last_tool and ag.state == "running":
                                ag_bits.append(f"▸{ag.last_tool}")
                            used_cols = 8 + lbl_w
                            if ag_bits:
                                metrics_s = " · ".join(ag_bits)
                                met_w = min(18, max(8, len(metrics_s)))
                                out.append(f" {metrics_s:<{met_w}}", style="#8aa8cc")
                                used_cols += 1 + met_w
                            if ag.summary and (w - used_cols) >= 12:
                                s_col = "#fca5a5" if ag.state == "error" else "#94a3b8"
                                out.append(" │ " + _clip(ag.summary, max(10, w - used_cols - 4)), style=s_col)
                            out.append("\n")
                        if len(ph.agents) > len(shown_agents):
                            out.append(p_pipe + f"╰─ … +{len(ph.agents) - len(shown_agents)} agentes más en esta fase\n", style="#64748b")
                elif not wt.error:
                    out.append("╰─ Ejecución completada\n", style="#64748b")

                if filtered_logs:
                    for l_i, lg in enumerate(filtered_logs[:3]):
                        l_br = "╰─ " if l_i == len(filtered_logs[:3]) - 1 else "├─ "
                        out.append(l_br, style="#3b5270")
                        out.append("• " + _clip(lg, max(40, w - 6)) + "\n", style="#d9b15f")

        if skill_items:
            if wf_tasks:
                out.append("\n")
            out.append("◈ PIPELINE · SKILLS\n", style="bold #8aa8cc")
            for idx, sk in enumerate(skill_items[:6]):
                br = "╰─► " if idx == len(skill_items[:6]) - 1 else "├─► "
                out.append(br, style="#2f4058")
                out.append(sk + "\n", style="#cbd5e1")

        if nodes:
            if wf_tasks or skill_items:
                out.append("\n")
            out.append(f"● SUBAGENTES ({len(nodes)})\n", style="bold #c46a6a")
            for idx, node in enumerate(nodes):
                is_last = idx == len(nodes) - 1
                br = "╰─ " if is_last else "├─ "
                pipe = "   " if is_last else "│  "
                s_icon, s_style = _STATUS_LOOK.get(node["status"], ("·", "#94a3b8"))
                metrics = " · ".join(b for b in (node["dur"], f"{node['tools']}t" if node["tools"] else "") if b)
                role = _clip(node["agent_type"], 14)
                name_w = max(12, w - len(br) - len(role) - len(metrics) - 6)
                out.append(br, style="#2f4058")
                out.append(f"{s_icon} ", style=s_style)
                out.append(f"{role} ", style="#c46a6a")
                out.append(f"{_clip(node['name'], name_w)}", style="bold #f8fafc")
                if metrics:
                    out.append(f"  {metrics}", style="#8aa8cc")
                out.append("\n")
                if node["detail"]:
                    out.append(pipe + "  ", style="#2f4058")
                    out.append(_clip(node["detail"], max(20, w - 6)) + "\n", style="#64748b")
        elif not wf_tasks:
            out.append("○ Sin subagentes ni workflows delegados\n", style="bold #94a3b8")
            out.append("  Ejecución inline directa\n", style="#64748b")

        if interactions:
            out.append("\n◆ MENSAJES INTER-AGENTE\n", style="bold #8aa8cc")
            for ts, ikind, summ in interactions[-8:]:
                arrow = "◄──" if ikind == "recv" else "──►"
                color = "#5ec49b" if ikind == "recv" else ("#8aa8cc" if ikind == "msg" else "#d9b15f")
                out.append(f"  {ts[:5]} ", style="#64748b")
                out.append(f"{arrow} ", style=f"bold {color}")
                out.append(_clip(summ, max(40, w - 14)) + "\n", style="#e2e8f0")

        return out

    # ── COMPACT SIDEBAR TREE (`expanded=False`, ~30-34 cols) ────────────────────
    if wf_tasks:
        out.append(f"◈ WORKFLOWS ({len(wf_tasks)})\n", style="bold #a78bfa")
        for idx, wt in enumerate(wf_tasks[:6]):
            is_last_w = (idx == len(wf_tasks[:6]) - 1) and not skill_items and not nodes and not interactions
            br = "╰─" if is_last_w else "├─"
            pipe = "  " if is_last_w else "│ "
            wname = _clean_workflow_name(wt.title or wt.id)
            dur_s = format_duration_compact(wt.duration_seconds) if wt.duration_seconds > 0 else ""
            s_icon, s_style = _STATUS_LOOK.get(wt.status, ("·", "#94a3b8"))

            name_budget = max(10, w - (len(dur_s) + 8 if dur_s else 7))
            out.append(f"{br}◈ ", style="bold #a78bfa")
            out.append(f"{_clip(wname, name_budget)} ", style="bold #f8fafc")
            out.append(s_icon, style=s_style)
            if dur_s:
                out.append(f" {dur_s}", style="#8aa8cc")
            out.append("\n")

            if wt.phases or wt.subagents or wt.total_tokens:
                out.append(pipe + " ", style="#2f4058")
                if wt.phases:
                    out.append_text(workflow_phase_bar(wt.phases, max_blocks=7))
                    done_p = sum(1 for p in wt.phases if p.status in ("done", "completed", "finished"))
                    out.append(f" {done_p}/{len(wt.phases)}", style="bold #cbd5e1")
                if wt.subagents:
                    out.append(f" · {len(wt.subagents)}ag", style="#c46a6a")
                if wt.total_tokens > 0:
                    out.append(f" · {format_tokens_compact(wt.total_tokens)}", style="#9aa59c")
                out.append("\n")

            if wt.error and wt.status in ("failed", "partial"):
                out.append(pipe + " ", style="#2f4058")
                out.append("✗ ", style="bold #f87171")
                out.append(_clip(wt.error, max(16, w - 3)) + "\n", style="#fca5a5")
            elif wt.status == "running" and wt.subagents:
                active_ags = [a for a in wt.subagents if a.state in ("running", "queued")][:2]
                for ag in active_ags:
                    out.append(pipe + " ", style="#2f4058")
                    out.append("▸ ", style="bold #d9b15f")
                    lbl_t = f"{ag.label}" + (f" · {ag.last_tool}" if ag.last_tool else "")
                    out.append(_clip(lbl_t, max(14, w - 6)) + "\n", style="#fde68a")
            elif wt.phases:
                trail_parts: List[str] = []
                for ph in wt.phases[:3]:
                    p_ic, _ = _STATUS_LOOK.get(ph.status, ("·", ""))
                    trail_parts.append(f"{p_ic}{_clip(ph.title, 6)}")
                if len(wt.phases) > 3:
                    trail_parts.append(f"+{len(wt.phases) - 3}")
                out.append(pipe + " ", style="#2f4058")
                out.append(" → ".join(trail_parts) + "\n", style="#94a3b8")

    if skill_items:
        out.append("◈ PIPELINE\n", style="bold #8aa8cc")
        for idx, wf in enumerate(skill_items[:3]):
            br = "╰─► " if idx == len(skill_items[:3]) - 1 and not nodes else "├─► "
            out.append(br, style="#2f4058")
            out.append(_clip(wf, max(16, w - 5)) + "\n", style="#cbd5e1")

    if nodes:
        out.append(f"● SUBAGENTES ({len(nodes)})\n", style="bold #c46a6a")
        for idx, node in enumerate(nodes):
            is_last = idx == len(nodes) - 1 and not interactions
            branch = "╰─" if is_last else "├─"
            pipe = "   " if is_last else "│  "
            s_icon, s_style = _STATUS_LOOK.get(node["status"], ("·", "#94a3b8"))
            dur_s = node["dur"]
            name_budget = max(12, w - (len(dur_s) + 8 if dur_s else 7))

            out.append(f"{branch}► ", style="bold #d9b15f")
            out.append(f"{_clip(node['name'], name_budget)} ", style="bold #f8fafc")
            out.append(s_icon, style=s_style)
            if dur_s:
                out.append(f" {dur_s}", style="#8aa8cc")
            out.append("\n")

            if node["detail"]:
                out.append(pipe, style="#2f4058")
                if node["status"] in ("finished", "completed", "done"):
                    out.append(" ╰─◄ ", style="bold #34d399")
                else:
                    out.append(" ╰─► ", style="bold #fbbf24")
                out.append(_clip(node["detail"], max(14, w - 8)) + "\n", style="#94a3b8")
    elif not wf_tasks:
        out.append("○ Sin subagentes delegados\n", style="bold #94a3b8")
        out.append("  Ejecución inline directa\n", style="#64748b")

    if interactions:
        out.append("◆ MENSAJES\n", style="bold #8aa8cc")
        for ts, ikind, summ in interactions[-4:]:
            arrow = "◄─" if ikind == "recv" else "─►"
            color = "#5ec49b" if ikind == "recv" else ("#8aa8cc" if ikind == "msg" else "#d9b15f")
            out.append(f"  {ts[:5]} ", style="#64748b")
            out.append(f"{arrow} ", style=f"bold {color}")
            out.append(_clip(summ, max(14, w - 11)) + "\n", style="#e2e8f0")

    return out


SEVERITY_COLORS = {"critical": "#c46a6a", "high": "#c46a6a", "medium": "#d9b15f", "low": "#9aa59c"}
LEVEL_COLORS = {"error": "#c46a6a", "warn": "#d9b15f", "info": "#8aa8cc"}
KIND_COLORS = {"gotcha": "#c46a6a", "lesson": "#9aa59c", "adr": "#8aa8cc", "spec": "#d9b15f", "plan": "#d9b15f"}


def kind_text(kind: str) -> Text:
    return Text(kind.upper(), style=f"bold {KIND_COLORS.get(kind.lower(), '#cbd5e1')}")


def severity_text(sev: str) -> Text:
    return Text(sev.upper(), style=f"bold {SEVERITY_COLORS.get(sev.lower(), '#94a3b8')}")


def level_text(level: str) -> Text:
    return Text(level.upper(), style=f"bold {LEVEL_COLORS.get(level.lower(), '#94a3b8')}")


_LESSON_EVIDENCE_RE = re.compile(r"\s*\(evidencia:\s*(.*)\)\s*$", re.DOTALL | re.IGNORECASE)


def parse_lesson_entry(raw: str) -> Tuple[str, str, str, str]:
    """Parse a LEDGER.md lesson line into `(date, artifact, effect, evidence)`."""
    text = raw.strip().lstrip("-• ").strip()
    date_s = "-"
    rest = text
    if "·" in text:
        head, tail = text.split("·", 1)
        clean_head = head.replace("**", "").strip()
        if re.match(r"^\d{4}-\d{2}-\d{2}$", clean_head):
            date_s = clean_head
            rest = tail.strip()

    evidence_s = ""
    m_ev = _LESSON_EVIDENCE_RE.search(rest)
    if m_ev:
        evidence_s = m_ev.group(1).strip()
        rest = rest[: m_ev.start()].strip()

    artifact_s = ""
    effect_s = rest
    for arrow in ("→", "->"):
        if arrow in rest:
            art, eff = rest.split(arrow, 1)
            artifact_s = art.replace("`", "").strip()
            effect_s = eff.strip()
            break

    return date_s, artifact_s, effect_s, evidence_s


def format_lesson_detail(raw: str) -> Text:
    """Render a LEDGER.md lesson cleanly with separate Fecha, Artefacto, Regla, and Evidencia."""
    date_s, artifact_s, effect_s, evidence_s = parse_lesson_entry(raw)
    t = Text()
    t.append("Fecha       ", style="bold #94a3b8")
    t.append(f"{date_s}\n", style="#8aa8cc")
    if artifact_s:
        t.append("Artefacto   ", style="bold #94a3b8")
        t.append(f"{artifact_s}\n", style="bold #d9b15f")
    t.append("\nRegla / Efecto\n", style="bold #34d399")
    t.append(f"  {effect_s.replace('`', '')}\n", style="#f8fafc")
    if evidence_s:
        t.append("\nEvidencia\n", style="bold #8aa8cc")
        t.append(f"  {evidence_s.replace('`', '')}\n", style="#cbd5e1")
    return t


def format_knowledge_zoom(rag, findings: Sequence, gotchas: Sequence) -> Text:
    """Full-screen RAG & harness report: what the RAG retrieves, then harness health."""
    t = Text()

    def heading(title: str, hint: str = "") -> None:
        t.append(f"{title}\n", style="bold #d9b15f")
        if hint:
            t.append(f"{hint}\n", style="#64748b")
        t.append("\n")

    heading(
        "Contexto RAG (aos context)",
        "Lo que un agente recibe al empezar una tarea: fragmentos de .aos/ más parecidos a la consulta.",
    )
    if rag is None:
        t.append("  Cargando índice…\n\n", style="#64748b")
    else:
        t.append("  Modo      ", style="bold #94a3b8")
        t.append(rag.mode, style="bold #8aa8cc")
        t.append(f"   {rag.indexed_files} archivos indexados", style="#cbd5e1")
        if rag.reindexed_files:
            t.append(f" · {rag.reindexed_files} reindexados", style="#64748b")
        t.append("\n  Consulta  ", style="bold #94a3b8")
        t.append(f"{rag.query}\n" if rag.query else "(ninguna)\n", style="#e2e8f0" if rag.query else "#64748b")
        if rag.note:
            t.append(f"            {rag.note}\n", style="#64748b")
        t.append("\n")
        for i, hit in enumerate(rag.results, 1):
            t.append(f"  {i:>2}  ", style="#475569")
            t.append_text(kind_text(hit.kind))
            t.append(f"  {hit.score:.2f}  ", style="#94a3b8")
            t.append(hit.title, style="bold #f8fafc")
            if hit.section:
                t.append(f" › {hit.section}", style="#8aa8cc")
            t.append(f"\n      {hit.path}\n", style="#475569")
            snippet = " ".join(hit.snippet.split())
            if snippet:
                t.append(f"      {_clip(snippet, 160)}\n", style="#94a3b8")
            t.append("\n")
        if not rag.results:
            t.append("  Sin resultados. ", style="#64748b")
            t.append("Escribe una consulta en el buscador de la pestaña 5 para ver qué recuperaría.\n\n", style="#8aa8cc")

    heading("Auditoría del harness (aos doctor)")
    for f in findings:
        t.append("  ")
        t.append_text(level_text(f.level))
        t.append(f"  {f.area}", style="bold #e2e8f0")
        t.append(f"  {f.message}\n", style="#cbd5e1")
    if not findings:
        t.append("  OK", style="bold #34d399")
        t.append("  0 hallazgos\n", style="#cbd5e1")

    t.append("\n")
    heading("Gotchas abiertos (por gravedad)")
    for g in gotchas:
        t.append("  ")
        sev = severity_text(g["severity"])
        sev.pad_right(8 - len(sev.plain))
        t.append_text(sev)
        t.append(f"{g['date']}  ", style="#64748b")
        t.append(f"{g['title']}\n", style="#e2e8f0")
    if not gotchas:
        t.append("  Sin gotchas registrados.\n", style="#64748b")
    return t
