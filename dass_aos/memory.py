"""Módulo de refresco de memoria e inspección de gotchas al inicio de sesión."""
from __future__ import annotations

import datetime as dt
import json
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from .constants import AOS_DIR_NAME, configure_utf8_output
from .rag import search_context
from .scanners import check_tool_installed, checkov_applies
from .specs import open_specs
from .sync import read_config
from .native.manifest import native_status

# live-verify's web path (ADR-006) needs playwright-cli only when there is a web frontend
WEB_FRONTEND_GLOBS = ["package.json", "*/package.json", "*.html", "*/*.html"]
NOT_FRONTEND_DIRS = {"htmlcov", "site"}  # coverage and mkdocs output, not an app


SEVERITY_RANK = {"critical": 0, "high": 1, "medium": 2, "low": 3}
CLOSED_STATUSES = {"resuelta", "resolved"}


def _gotcha_meta(path: Path) -> Tuple[str, str, str]:
    """(title, severity, status) from the frontmatter; the title falls back to the first `# ` heading."""
    title, severity, status = path.stem, "", ""
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError):
        return title, severity, status
    in_frontmatter = bool(lines) and lines[0].strip() == "---"
    for i, line in enumerate(lines):
        if in_frontmatter and i > 0 and line.strip() == "---":
            in_frontmatter = False
            continue
        if in_frontmatter:
            key, _, value = line.partition(":")
            value = value.strip().strip("\"'")
            if key == "title" and value:
                title = value
            elif key == "severity":
                severity = value.lower()
            elif key == "status":
                status = value.lower()
        elif line.startswith("# "):
            if title == path.stem:
                title = line[2:].strip()
            break
    return title, severity, status


def list_recent_gotchas(project_root: Path, limit: int = 5) -> List[Tuple[str, Path, dt.date, str]]:
    """Open gotchas first, by severity; same severity, most recently modified first."""
    gotchas_dir = project_root / AOS_DIR_NAME / "knowledge" / "gotchas"
    if not gotchas_dir.exists():
        gotchas_dir = project_root / "knowledge" / "gotchas"

    if not gotchas_dir.exists():
        return []

    files = [
        p for p in gotchas_dir.glob("*.md")
        if p.name.lower() != "readme.md"
    ]
    entries = []
    for g in files:
        title, severity, status = _gotcha_meta(g)
        mtime = g.stat().st_mtime
        key = (status in CLOSED_STATUSES, SEVERITY_RANK.get(severity, len(SEVERITY_RANK)), -mtime)
        entries.append((key, (title, g, dt.datetime.fromtimestamp(mtime, dt.timezone.utc).date(), severity)))
    entries.sort(key=lambda e: e[0])
    return [entry for _, entry in entries[:limit]]


def list_recent_lessons(project_root: Path, limit: int = 3, max_evidence_chars: int = 140) -> List[str]:
    """Most recent rows of `.aos/knowledge/lessons/LEDGER.md` (newest first, as written)."""
    ledger = project_root / AOS_DIR_NAME / "knowledge" / "lessons" / "LEDGER.md"
    if not ledger.exists():
        return []
    lessons: List[str] = []
    try:
        for line in ledger.read_text(encoding="utf-8").splitlines():
            if not line.startswith("|") or line.startswith("|-") or line.startswith("| Fecha"):
                continue
            cells = [c.strip() for c in line.strip("|").split("|")]
            if len(cells) < 4 or not any(cells):
                continue
            if cells[1].lstrip("`").startswith("<"):  # template placeholder row
                continue
            ev = cells[2]
            if max_evidence_chars > 0 and len(ev) > max_evidence_chars:
                ev = ev[: max_evidence_chars - 1].rstrip() + "…"
            lessons.append(f"**{cells[0]}** · {cells[1]} → {cells[3]} (evidencia: {ev})")
    except OSError:
        return []
    return lessons[:limit]


def get_active_plan_info(project_root: Path) -> Optional[Tuple[str, str]]:
    """Encuentra el primer plan activo y su siguiente tarea pendiente."""
    plans_dir = project_root / AOS_DIR_NAME / "plans" / "active"
    if not plans_dir.exists():
        plans_dir = project_root / "plans" / "active"

    if not plans_dir.exists():
        return None

    # NNN-x.design.md sorts before NNN-x.md and is shared context, not a plan (phased-delivery §3)
    plans = sorted(
        p for p in plans_dir.glob("*.md") if p.name.lower() != "readme.md" and not p.name.endswith(".design.md")
    )
    if not plans:
        return None

    first_plan = plans[0]
    plan_title = first_plan.stem
    next_task = "(no hay tareas pendientes)"

    try:
        content = first_plan.read_text(encoding="utf-8")
        for line in content.splitlines():
            if line.startswith("# "):
                plan_title = line[2:].strip()
            elif line.strip().startswith("- [ ]") and next_task == "(no hay tareas pendientes)":
                next_task = line.strip()[5:].strip()
    except Exception:
        pass

    return (f"{plan_title} ({first_plan.name})", next_task)


def rtk_status(project_root: Path) -> Dict[str, bool]:
    """Detect whether rtk is enabled in .aos/config.json, installed on PATH, and has a global Claude Code hook."""
    try:
        enabled = read_config(project_root).get("rtk") is not False
    except (ValueError, OSError):
        enabled = True
    installed = bool(check_tool_installed("rtk"))
    global_hook = False
    settings_path = Path.home() / ".claude" / "settings.json"
    try:
        if settings_path.exists():
            data = json.loads(settings_path.read_text(encoding="utf-8", errors="replace"))
            pre = data.get("hooks", {}).get("PreToolUse", [])
            global_hook = "rtk" in json.dumps(pre).lower()
    except (ValueError, OSError):
        global_hook = False
    return {
        "enabled": enabled,
        "installed": installed,
        "global_claude_hook": global_hook,
    }


def missing_dependencies(project_root: Path) -> List[Tuple[str, str]]:
    """External tools that apply to this project but are not on PATH (warn only, never fail)."""
    deps = [
        ("semgrep", "pip install dass-aos[scan] (o pip install semgrep)"),
        ("codebase-memory-mcp", "ver README, sección Dependencias externas"),
    ]
    if checkov_applies(project_root):
        deps.append(("checkov", "pip install dass-aos[scan] (o pip install checkov)"))
    missing = [(name, hint) for name, hint in deps if not check_tool_installed(name)]
    # ponytail: shallow globs, a web app nested deeper than one folder goes undetected
    if any(
        p.relative_to(project_root).parts[0] not in NOT_FRONTEND_DIRS
        for g in WEB_FRONTEND_GLOBS
        for p in project_root.glob(g)
    ):
        if not check_tool_installed("playwright-cli"):
            missing.append(("playwright-cli", "npm install -g @playwright/cli@latest && playwright-cli install --skills -g"))
        elif (project_root / AOS_DIR_NAME / "native" / "claude-code.json").exists() and not any(
            (base / ".claude" / "skills" / "playwright-cli").exists() for base in (Path.home(), project_root)
        ):
            missing.append(("skill playwright-cli (Claude Code)", "playwright-cli install --skills -g"))
        if not any(
            (base / folder / "skills" / name).exists()
            for base in (Path.home(), project_root)
            for folder in (".agents", ".claude")
            for name in ("modern-web-guidance", "web-platform", "baseline")
        ):
            missing.append(("modern-web-guidance (Chrome)", "npx modern-web-guidance@latest install (o: npx skills add GoogleChrome/modern-web-guidance)"))
    return missing


def _fmt_tokens(n: int) -> str:
    if n >= 1_000_000:
        return f"{n / 1_000_000:.1f}M"
    return f"{n / 1000:.1f}k" if n >= 1000 else str(n)


def _claude_recent_tokens(project_root: Path, claude_home: Path, window: float = 86400.0) -> int:
    """Lifetime tokens (with subagents) of this project's Claude sessions touched within `window` seconds."""
    import time

    from .telemetry import _find_claude_project_dir, _parse_claude_tokens  # ponytail: heavy module, load lazily

    proj_dir = _find_claude_project_dir(project_root.resolve(), claude_home)
    if proj_dir is None or not proj_dir.is_dir():
        return 0
    now, counted, total = time.time(), set(), 0
    for jpath in sorted(proj_dir.glob("*.jsonl"), key=lambda p: p.stat().st_mtime):
        if now - jpath.stat().st_mtime <= window:
            sub_root = proj_dir / jpath.stem / "subagents"
            subs = sorted(sub_root.glob("*.jsonl")) if sub_root.is_dir() else []
            total += _parse_claude_tokens(jpath, jpath.stem, jpath.stem, subs, counted)[0].total_tokens
    return total


def resources_line(project_root: Path, tool: str = "claude-code", claude_home: Optional[Path] = None) -> str:
    """One line of real resource signals so the agent can plan its scope (PRD 004 · CA-7). Never raises."""
    import time

    from .rate_limits import WINDOWS, fmt_eta, load_rate_limits

    parts = [f"hora {dt.datetime.now().astimezone().strftime('%Y-%m-%d %H:%M %z')}"]
    if tool != "claude-code":
        return parts[0]  # Antigravity quota is not exposed locally
    home = claude_home if claude_home is not None else Path.home() / ".claude"
    try:
        limits = load_rate_limits(home)
        now = time.time()
        for key, label, _span in WINDOWS:
            if key in limits:
                pct, reset = limits[key]
                parts.append(f"Claude {label} {pct:.0f}% (reset en {fmt_eta(reset - now)})")
    except Exception:  # resource hints are optional; never break the session refresh
        pass
    try:
        tokens = _claude_recent_tokens(project_root, home)
        if tokens:
            parts.append(f"tokens sesiones activas 24h {_fmt_tokens(tokens)}")
    except Exception:
        pass
    return " · ".join(parts)


def run_memory_refresh(
    project_root: Path, gotchas_limit: int = 5, brief: bool = False, tool: str = "claude-code"
) -> str:
    """Ejecuta el refresco de inicio de sesión y devuelve el resumen en Markdown."""
    configure_utf8_output()
    now_str = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")

    if brief:
        plan_info = get_active_plan_info(project_root)
        gotchas = list_recent_gotchas(project_root, min(gotchas_limit, 3))
        lessons = list_recent_lessons(project_root, limit=2, max_evidence_chars=90)
        missing = missing_dependencies(project_root)
        lines = [f"# DASS-AOS · Brief ({now_str})", f"- **Recursos**: {resources_line(project_root, tool)}"]
        if plan_info:
            lines.append(f"- **Plan**: {plan_info[0]} → **Siguiente**: {plan_info[1]}")
        else:
            lines.append("- **Plan**: ninguno activo (`aos plan new feature --title <titulo>`).")
        if gotchas:
            lines.append(
                "- **Gotchas**: "
                + " | ".join(f"{t} ({sev or '-'}, `{p.name}`)" for t, p, _, sev in gotchas)
            )
        if lessons:
            lines.append("- **Lecciones**: " + " | ".join(lessons))
        if plan_info and not plan_info[1].startswith("(no hay tareas"):
            ctx = search_context(
                project_root, query=plan_info[1], exclude_kinds=("plan",), limit=2, fast=True, max_tokens=200
            )
            for hit in ctx.results:
                lines.append(f"- **[{hit.kind.upper()}] {hit.title}** (`{hit.path}`): {hit.snippet}")
        if missing:
            lines.append("- **Faltan**: " + ", ".join(f"`{n}`" for n, _ in missing))
        output = "\n".join(lines)
        print(output)
        return output

    lines = [
        "# DASS-AOS · Refresco de Memoria al Inicio de Sesión",
        f"_Marca de tiempo: {now_str}_",
        f"**Recursos**: {resources_line(project_root, tool)}",
        "",
        "## 1. Trampas y Gotchas Prioritarias (abiertas, por gravedad)",
    ]

    gotchas = list_recent_gotchas(project_root, gotchas_limit)
    if not gotchas:
        lines.append("- (No hay gotchas registrados aún. Documenta trampas en `.aos/knowledge/gotchas/` a medida que las descubras)")
    else:
        for title, path, date_val, severity in gotchas:
            lines.append(f"- **{title}** ({severity or 'sin gravedad'} · `{path.name}`, {date_val.isoformat()})")

    lines.extend([
        "",
        "## 2. Estado de Memoria del Código (Codebase Memory)",
    ])

    lines.append("- codebase-memory indexa cada proyecto en la base de datos del usuario (no en `.aos/`). Si `search_graph` no encuentra este proyecto, ejecuta `index_repository` con su ruta.")
    lines.append("- **Guía**: Antes de modificar código, ejecuta `search_graph` o `query_graph` para inspeccionar dependencias entre módulos.")

    lines.extend([
        "",
        "## 3. Especificaciones Abiertas (PRD / TRD)",
    ])

    specs = open_specs(project_root)
    if not specs:
        lines.append("- Ninguna. Crea una con `aos spec new prd --title <titulo>` antes de escribir contratos.")
    else:
        for spec in specs:
            missing = "" if spec.has_counterpart else " · **falta su pareja**"
            lines.append(f"- **{spec.kind.upper()}** {spec.title} (`{spec.path.name}`, {spec.status}){missing}")
        if any(not s.has_counterpart for s in specs):
            lines.append("- La pareja se crea con el mismo título: `aos spec new prd|trd --title \"<titulo>\"` (reutiliza el NNN).")

    lines.extend([
        "",
        "## 4. Plan Activo y Siguiente Tarea",
    ])

    plan_info = get_active_plan_info(project_root)
    if plan_info:
        plan_title, next_task = plan_info
        lines.append(f"- **Plan Activo**: {plan_title}")
        lines.append(f"- **Siguiente Tarea**: {next_task}")
    else:
        lines.append("- No se encontraron planes activos en `.aos/plans/active/`.")
        lines.append("- Crea uno ejecutando `aos plan new feature --title <titulo>`.")

    lines.extend([
        "",
        "## 5. Adaptación Nativa (adapt-native)",
    ])
    status = native_status(project_root)
    if status:
        lines.extend(f"- `{tool}`: {state}" for tool, state in status.items())
    else:
        lines.append("- Ninguna herramienta adaptada aún: `aos adapt-native claude-code --yes` / `aos adapt-native antigravity --yes`, o la skill `adapt-native` en otras herramientas.")

    lines.extend([
        "",
        "## 6. Lecciones Recientes",
    ])
    lessons = list_recent_lessons(project_root)
    if lessons:
        lines.extend(f"- {lesson}" for lesson in lessons)
    else:
        lines.append("- Ninguna. Las lecciones con evidencia se anotan en `.aos/knowledge/lessons/LEDGER.md` al cerrar una fase.")

    lines.extend(["", "## 7. Dependencias Externas"])
    missing = missing_dependencies(project_root)
    if missing:
        lines.extend(f"- Falta `{name}`: {hint}" for name, hint in missing)
    else:
        lines.append("- Todas las dependencias que aplican están instaladas.")
    rtk_info = rtk_status(project_root)
    if rtk_info["enabled"]:
        if rtk_info["installed"]:
            hook_note = "hook global activo en `~/.claude/settings.json`" if rtk_info["global_claude_hook"] else "disponible en PATH"
            lines.append(f"- Opcional `rtk`: instalado ({hook_note}).")
        else:
            lines.append("- Opcional `rtk` (compresor de tokens CLI): no detectado en PATH (`\"rtk\": false` en `.aos/config.json` para ocultar).")

    lines.extend(["", "## 8. Contexto Relevante (RAG)"])
    if plan_info and not plan_info[1].startswith("(no hay tareas"):
        ctx = search_context(
            project_root,
            query=plan_info[1],
            exclude_kinds=("plan",),
            limit=3,
            fast=True,
            max_tokens=300,
        )
        lines.append(f"- Modo: `{ctx.mode}` · Consulta: `{ctx.query}`")
        if ctx.results:
            for hit in ctx.results:
                lines.append(f"- **[{hit.kind.upper()}] {hit.title}** › _{hit.section}_ (`{hit.path}`): {hit.snippet}")
        else:
            lines.append("- Sin coincidencias específicas en `.aos/` para esta tarea.")
    else:
        lines.append("- Ejecuta `aos context \"<tema>\"` antes de modificar código para recuperar gotchas, ADRs, specs y contratos relacionados.")

    lines.extend([
        "",
        "---",
        "**Estado de Preparación**: Listo para ejecutar el gate de Pre-Tarea.",
    ])

    output = "\n".join(lines)
    print(output)
    return output
