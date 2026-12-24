"""`aos doctor`: read-only audit of the agent harness this project builds (ADR-008).

It answers one question: does what the agent actually loads match what `.aos/` says it should?
It never writes anything and, by default, never fails a build: diagnosis only (`--strict` turns
error-level findings into a non-zero exit).

The taxonomy it audits comes from Harness² (google-research/harness2): every artifact has a
runtime cost class — always-on prose (the managed block), on-demand (skills), delegated
(subagents) and enforced (hooks). Always-on prose is the expensive one.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional

from .constants import AOS_DIR_NAME, TOOL_FILES, configure_utf8_output
from .memory import missing_dependencies, rtk_status
from .native.manifest import native_status
from .specs import open_specs, read_frontmatter
from .sync import (
    TOOL_VOCABULARY,
    build_managed_block,
    configured_tools,
    get_available_agents,
    get_available_skills,
    validate_tools_allowed,
)
from .ui import (
    Card,
    badge_error,
    badge_info,
    badge_warn,
    bold,
    dim,
    green,
    red,
    yellow,
)

# Always-on prose competes with the agent's output budget; Antigravity caps its rules at 20k tokens.
ALWAYS_ON_WARN_CHARS = 8_000
ALWAYS_ON_ERROR_CHARS = 20_000
SKILL_LARGE_BYTES = 8_192
CHARS_PER_TOKEN = 4
VALID_COSTS = {"always-on", "on-demand", "enforced", "delegated"}


@dataclass(frozen=True)
class Finding:
    """One diagnostic line: level, area and what to do about it."""

    level: str  # error | warn | info
    area: str
    message: str


def _spec_files(directory: Path) -> List[Path]:
    if not directory.exists():
        return []
    return sorted(p for p in directory.glob("*.md") if not p.stem.endswith(".local"))


def check_skill_frontmatter(project_root: Path) -> List[Finding]:
    """A skill dropped silently at load (missing name/description) is invisible to everyone."""
    out: List[Finding] = []
    directory = project_root / AOS_DIR_NAME / "skills" / "specs"
    for path in _spec_files(directory):
        meta = read_frontmatter(path)
        name = (meta.get("name") or "").strip()
        if not name:
            out.append(Finding("error", path.name, "sin `name:` en el frontmatter: se descarta en silencio al cargar"))
        elif name != path.stem:
            out.append(Finding("error", path.name, f"`name: {name}` no coincide con el archivo: debe ser `{path.stem}`"))
        if not (meta.get("description") or "").strip():
            out.append(Finding("error", path.name, "sin `description:`: la skill no se puede invocar por descripción"))
        cost = (meta.get("cost") or "").strip()
        if not cost:
            out.append(Finding("warn", path.name, "sin `cost:` (always-on | on-demand | enforced | delegated)"))
        elif cost not in VALID_COSTS:
            out.append(Finding("error", path.name, f"`cost: {cost}` no es válido; usa {', '.join(sorted(VALID_COSTS))}"))
        try:
            size = path.stat().st_size
            if size > SKILL_LARGE_BYTES:
                out.append(
                    Finding(
                        "info",
                        path.name,
                        f"skill extensa ({size} bytes, ~{size // CHARS_PER_TOKEN} tokens al cargarse; cost: {cost or '?'})",
                    )
                )
        except OSError:
            pass
    return out


def check_agent_frontmatter(project_root: Path) -> List[Finding]:
    out: List[Finding] = []
    directory = project_root / AOS_DIR_NAME / "agents"
    for path in _spec_files(directory):
        meta = read_frontmatter(path)
        if not (meta.get("description") or "").strip():
            out.append(Finding("error", path.name, "rol sin `description:`"))
        if "tools_allowed" not in meta:
            out.append(Finding("warn", path.name, "rol sin `tools_allowed:`"))
    return out


def check_shadowed_skills(project_root: Path, *, _cache: Optional[Dict[str, Any]] = None) -> List[Finding]:
    """A skill that never reaches the instructions is work that looks done and isn't.

    An unconditional skill in `.aos/skills/specs/` is always listed; the only way it is not is a
    conditional one (`applies_when`) that does not match this project, which is reported as info.
    A malformed `applies_when` breaks the whole list, so it is an error, never a crash.
    """
    out: List[Finding] = []
    try:
        listed = set(_get_cached_skills(project_root, _cache))
    except (ValueError, json.JSONDecodeError) as exc:
        return [Finding("error", ".aos/skills/specs", f"no se pudo construir la lista de skills: {exc}")]

    directory = project_root / AOS_DIR_NAME / "skills" / "specs"
    for path in _spec_files(directory):
        if path.stem in listed:
            continue
        out.append(Finding("info", path.name, "skill condicional (`applies_when`): ahora no aplica a este proyecto"))
    return out


def check_orphan_locals(project_root: Path) -> List[Finding]:
    """`.local.md` additions with no base file are dead weight the engine never renders."""
    out: List[Finding] = []
    for sub in ("agents", "skills/specs"):
        directory = project_root / AOS_DIR_NAME / sub
        if not directory.exists():
            continue
        for path in sorted(directory.glob("*.local.md")):
            base = path.with_name(path.name.replace(".local.md", ".md"))
            if not base.exists():
                out.append(Finding("warn", f"{sub}/{path.name}", "agregados .local.md sin archivo base"))
    return out


def _get_cached_skills(project_root: Path, cache: Optional[Dict[str, Any]]) -> List[str]:
    if cache is None:
        return get_available_skills(project_root)
    if "skills_error" in cache:
        raise cache["skills_error"]
    if "skills" not in cache:
        try:
            cache["skills"] = get_available_skills(project_root)
        except (ValueError, json.JSONDecodeError) as exc:
            cache["skills_error"] = exc
            raise
    return cache["skills"]


def _get_cached_agents(project_root: Path, cache: Optional[Dict[str, Any]]) -> List[str]:
    if cache is None:
        return get_available_agents(project_root)
    if "agents" not in cache:
        cache["agents"] = get_available_agents(project_root)
    return cache["agents"]


def _get_cached_native_status(project_root: Path, cache: Optional[Dict[str, Any]]) -> Dict[str, str]:
    if cache is None:
        return native_status(project_root)
    if "native_status" not in cache:
        skills = _get_cached_skills(project_root, cache)
        if "source_hash" not in cache:
            from .native import manifest as _manifest

            cache["source_hash"] = _manifest.native_source_hash(project_root, _available_skills=skills)
        cache["native_status"] = native_status(
            project_root, _available_skills=skills, _source_hash=cache["source_hash"]
        )
    return cache["native_status"]


def check_always_on_budget(project_root: Path, *, _cache: Optional[Dict[str, Any]] = None) -> List[Finding]:
    """The managed block is in context on every single turn: its size is a real cost."""
    out: List[Finding] = []
    seen_files: set[str] = set()
    for tool in configured_tools(project_root):
        filename = TOOL_FILES[tool]
        if filename in seen_files:
            continue
        seen_files.add(filename)
        target = project_root / filename
        if not target.exists():
            continue
        try:
            skills = _get_cached_skills(project_root, _cache)
            agents = _get_cached_agents(project_root, _cache)
            status = _get_cached_native_status(project_root, _cache)
            chars = len(
                build_managed_block(
                    filename,
                    project_root,
                    _available_agents=agents,
                    _available_skills=skills,
                    _native_status=status,
                )
            )
            total_chars = len(target.read_text(encoding="utf-8", errors="replace"))
        except (ValueError, OSError) as exc:
            out.append(Finding("error", filename, f"no se pudo construir el bloque gestionado: {exc}"))
            continue
        tokens = total_chars // CHARS_PER_TOKEN
        managed_tokens = chars // CHARS_PER_TOKEN
        if total_chars > ALWAYS_ON_ERROR_CHARS:
            level, note = "error", "por encima del límite de reglas de Antigravity (20k tokens)"
        elif total_chars > ALWAYS_ON_WARN_CHARS:
            level, note = "warn", "conviene mover detalle a una skill (on-demand) o activar `harness_profile: minimal`"
        else:
            level, note = "info", f"bloque managed ~{managed_tokens} tok"
        out.append(Finding(level, filename, f"always-on: {total_chars} chars (~{tokens} tokens) — {note}"))
    return out


# Harness anti-patterns that cost tokens without accuracy on current models (PRD 004 · CA-5,
# "Unhobbling agent harnesses", claude.dev 2026-12-08). Case-sensitive boosters: a lowercase
# "nunca" stated with its reason is a legitimate safeguard, not a booster. Words next to `/` or a
# backtick are data (severity lists like HIGH/CRITICAL, code spans), not emphasis.
ANTIPATTERNS = (
    ("refuerzo", re.compile(r"(?<![/`])\b(?:IMPORTANT|MUST|CRITICAL|OBLIGATORI[OA]S?|Obligatori[oa]s?)\b(?![/`])|be extra careful|ten (?:mucho|extremo) cuidado")),
    ("delegación obligatoria", re.compile(r"un agente por fase|asumir rol|declarar\W+(?:\w+\W+){0,4}rol\b|siempre delega|delega siempre|always delegate", re.I)),
    ("ritual de verificación", re.compile(r"double[- ]check|vuelve a comprobar|revisa dos veces|verifica dos veces|verifica antes de cerrar", re.I)),
    ("razonamiento guionizado", re.compile(r"<brainstorm>|<thinking>|think step by step|piensa paso a paso|escribe tu razonamiento", re.I)),
)
LINT_OK_MARK = "aos-lint: ok"


def _lint_text(text: str) -> Dict[str, List[str]]:
    hits: Dict[str, List[str]] = {}
    for line in text.splitlines():
        if LINT_OK_MARK in line:
            continue
        for kind, rx in ANTIPATTERNS:
            m = rx.search(line)
            if m:
                hits.setdefault(kind, []).append(m.group(0))
    return hits


def check_harness_antipatterns(project_root: Path) -> List[Finding]:
    """Structure written for earlier models: boosters, forced delegation, rituals, scripted reasoning.

    Instruction files under `harness_profile: standard` keep an explicit lifecycle on purpose
    (guided profile), so only `minimal` ones are linted. Diagnosis only: warn, never error.
    """
    from .sync import resolve_harness_profile

    targets: List[Path] = []
    for sub in ("hooks", "agents", "skills/specs"):
        targets.extend(_spec_files(project_root / AOS_DIR_NAME / sub))
    for filename in sorted({TOOL_FILES[t] for t in configured_tools(project_root)}):
        try:
            if resolve_harness_profile(project_root, filename) == "minimal":
                targets.append(project_root / filename)
        except ValueError:
            continue  # invalid profile is reported by the always-on check
    out: List[Finding] = []
    for path in targets:
        try:
            hits = _lint_text(path.read_text(encoding="utf-8", errors="replace"))
        except OSError:
            continue
        for kind, words in hits.items():
            sample = ", ".join(f"`{w}`" for w in dict.fromkeys(words))
            out.append(Finding("warn", path.name, f"{kind} ×{len(words)} ({sample}): di cuándo aplica y por qué, o marca `{LINT_OK_MARK}`"))
    return out


def check_tools_allowed(project_root: Path) -> List[Finding]:
    try:
        validate_tools_allowed(project_root)
    except ValueError as exc:
        return [Finding("error", ".aos/agents", str(exc).splitlines()[0])]
    return []


def check_native_status(project_root: Path, *, _cache: Optional[Dict[str, Any]] = None) -> List[Finding]:
    return [
        Finding("warn", f".aos/native/{tool}.json", state)
        for tool, state in _get_cached_native_status(project_root, _cache).items()
        if "DESACTUALIZADO" in state
    ]


def check_dependencies(project_root: Path) -> List[Finding]:
    out = [Finding("info", "dependencias", f"falta `{name}`: {hint}") for name, hint in missing_dependencies(project_root)]
    rtk_info = rtk_status(project_root)
    if rtk_info["enabled"] and rtk_info["installed"]:
        note = "hook global Claude activo" if rtk_info["global_claude_hook"] else "en PATH (ejecuta `aos adapt-native claude-code --yes` para hook local seguro)"
        out.append(Finding("info", "rtk", f"detectado — {note}"))
    return out


def check_specs(project_root: Path) -> List[Finding]:
    """A PRD without its TRD is a requirement nobody translated into a plan (ADR-007)."""
    return [
        Finding("warn", f".aos/specs/{spec.path.name}", f"{spec.kind.upper()} sin pareja ({'TRD' if spec.kind == 'prd' else 'PRD'})")
        for spec in open_specs(project_root, limit=100)
        if not spec.has_counterpart
    ]


def check_deny_paths(project_root: Path) -> List[Finding]:
    out: List[Finding] = []
    path = project_root / AOS_DIR_NAME / "config.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return out
    if isinstance(data, dict):
        dp = data.get("deny_paths")
        if not isinstance(dp, list) or not dp:
            out.append(Finding("warn", ".aos/config.json", "sin `deny_paths`: el pre-commit no bloquea secretos (.env, claves)"))
        mode = data.get("protected_paths_mode")
        if mode is not None and (not isinstance(mode, str) or mode.strip().lower() not in ("warn", "block")):
            out.append(Finding("warn", ".aos/config.json", f"`protected_paths_mode: {mode!r}` no es válido; usa \"warn\" o \"block\""))
    return out


def check_frictions(project_root: Path) -> List[Finding]:
    """Surface pending harness/environment friction reports recorded in `.aos/knowledge/frictions.md`."""
    path = project_root / AOS_DIR_NAME / "knowledge" / "frictions.md"
    if not path.is_file():
        return []
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    pending = sum(1 for ln in lines if ln.lstrip().startswith("- [ ]"))
    if not pending:
        return []
    return [Finding("info", "knowledge/frictions.md", f"{pending} fricción(es) abierta(s) del harness por revisar")]


def check_contracts(project_root: Path) -> List[Finding]:
    """Validate syntax of JSON contracts and flag empty contract files under `.aos/contracts/`."""
    out: List[Finding] = []
    contracts_dir = project_root / AOS_DIR_NAME / "contracts"
    if not contracts_dir.exists():
        return out
    for sub in ("http", "events", "schemas"):
        d = contracts_dir / sub
        if not d.exists():
            continue
        for path in sorted(d.iterdir()):
            if not path.is_file() or path.name.lower() == "readme.md" or path.name == ".gitkeep":
                continue
            rel = f".aos/contracts/{sub}/{path.name}"
            try:
                enc = "utf-8-sig" if path.suffix.lower() == ".json" else "utf-8"
                raw = path.read_text(encoding=enc)
            except (OSError, UnicodeDecodeError) as exc:
                out.append(Finding("error", rel, f"no se pudo leer el contrato: {exc}"))
                continue
            if not raw.strip():
                out.append(Finding("warn", rel, "contrato vacío"))
                continue
            if path.suffix.lower() == ".json":
                try:
                    json.loads(raw)
                except ValueError as exc:
                    out.append(Finding("error", rel, f"JSON inválido: {exc}"))
    return out


CHECKS = (
    check_skill_frontmatter,
    check_agent_frontmatter,
    check_shadowed_skills,
    check_orphan_locals,
    check_always_on_budget,
    check_harness_antipatterns,
    check_tools_allowed,
    check_native_status,
    check_specs,
    check_contracts,
    check_deny_paths,
    check_frictions,
    check_dependencies,
)


_CACHED_CHECKS = (check_shadowed_skills, check_always_on_budget, check_native_status)


def collect_findings(project_root: Path) -> List[Finding]:
    """Run every check; a broken check reports an error instead of taking the audit down with it."""
    findings: List[Finding] = []
    cache: Dict[str, Any] = {}
    for check in CHECKS:
        try:
            if check in _CACHED_CHECKS:
                findings.extend(check(project_root, _cache=cache))
            else:
                findings.extend(check(project_root))
        except Exception as exc:  # a diagnostic tool must report what it found, not crash on it
            findings.append(Finding("error", check.__name__, f"la comprobación falló: {exc}"))
    order = {"error": 0, "warn": 1, "info": 2}
    return sorted(findings, key=lambda f: (order[f.level], f.area))


def format_doctor_card(project_root: Path, findings: List[Finding], counts: Dict[str, int]) -> str:
    card = Card("Doctor", project_root.name)
    card.field("Ruta", dim(str(project_root)))
    card.field("Modo", dim("solo diagnóstico (read-only, no modifica archivos)"))
    card.empty()

    if not findings:
        card.line(f"  {green('✓')} {bold('Sin hallazgos')}: el harness cargado coincide con lo que declara `.aos/`.")
    else:
        card.line(bold("Hallazgos:"))
        badge_map = {
            "error": badge_error("ERROR"),
            "warn": badge_warn("AVISO"),
            "info": badge_info("INFO"),
        }
        for finding in findings:
            b = badge_map.get(finding.level, badge_info(finding.level.upper()))
            card.line(f"  {b}  {bold(finding.area)}: {finding.message}")

    card.empty()

    summary_parts = []
    if counts["error"] == 0 and counts["warn"] == 0:
        summary_parts.append(green(bold("✓ 0 errores · 0 avisos")))
    else:
        if counts["error"] > 0:
            summary_parts.append(red(bold(f"✖ {counts['error']} error(es)")))
        else:
            summary_parts.append(green("✓ 0 errores"))
        if counts["warn"] > 0:
            summary_parts.append(yellow(bold(f"▲ {counts['warn']} aviso(s)")))
        else:
            summary_parts.append(dim("0 avisos"))

    summary_parts.append(dim(f"{counts['info']} info"))
    card.field("Diagnóstico", " · ".join(summary_parts))
    card.field("Herramientas", dim(f"{', '.join(sorted(TOOL_VOCABULARY))}, shell:<prefijo>, mcp:<servidor>"))

    return card.render()


def run_doctor(project_root: Path, strict: bool = False) -> int:
    """Print the harness audit. Returns 1 only with `strict` and at least one error."""
    configure_utf8_output()
    root = project_root.resolve()
    findings = collect_findings(root)
    counts: Dict[str, int] = {level: 0 for level in ("error", "warn", "info")}
    for finding in findings:
        counts[finding.level] += 1

    print(format_doctor_card(root, findings, counts))
    if counts["error"] and strict:
        return 1
    return 0
