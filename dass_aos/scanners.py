"""Security scanning module for Semgrep (SAST) and Checkov (IaC)."""
from __future__ import annotations

import importlib.util
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Optional

from .constants import AOS_DIR_NAME, TEMPLATES_DIR, configure_utf8_output
from .sync import skill_applies
from .ui import (
    Card,
    badge_fail,
    badge_info,
    badge_pass,
    badge_skip,
    bold,
    dim,
    green,
    red,
    yellow,
)


def check_tool_installed(tool_name: str) -> Optional[str]:
    """Check PATH, then next to this Python (dass-aos[scan] in a non-activated venv)."""
    return shutil.which(tool_name) or shutil.which(tool_name, path=str(Path(sys.executable).parent))


def get_changed_files(project_root: Path) -> Optional[list[Path]]:
    """Return existing modified/untracked files from git, or None if not a git repo."""
    if not (project_root / ".git").exists():
        return None
    try:
        p1 = subprocess.run(
            ["git", "diff", "--name-only", "HEAD"],
            cwd=str(project_root),
            capture_output=True,
            text=True,
            check=False,
        )
        p2 = subprocess.run(
            ["git", "ls-files", "--others", "--exclude-standard"],
            cwd=str(project_root),
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:
        return None
    if p1.returncode != 0 and p2.returncode != 0:
        return None
    seen: list[Path] = []
    for raw in (p1.stdout + "\n" + p2.stdout).splitlines():
        rel = raw.strip()
        if not rel:
            continue
        candidate = (project_root / rel).resolve()
        if candidate.is_file() and candidate not in seen:
            seen.append(candidate)
    return seen


def run_semgrep(
    target_path: Path,
    dry_run: bool = False,
    strict: bool = False,
    config: str = "auto",
    files: Optional[list[Path]] = None,
) -> int:
    """Run Semgrep SAST scan or dry-run."""
    executable = check_tool_installed("semgrep")
    targets = [str(f) for f in files] if files else [str(target_path)]
    target_desc = f"{len(files)} archivo(s) modificados" if files else str(target_path)

    if not executable:
        print("[semgrep-scan] Semgrep is not installed in current environment.")
        if dry_run or not strict:
            print(f"[semgrep-scan] DRY-RUN: would execute -> semgrep --config {config} --config p/security-audit --error \"{target_desc}\"")
            print("[semgrep-scan] Install with: pip install semgrep")
            return 0
        else:
            print("[semgrep-scan] ERROR: Semgrep missing and strict mode enabled.", file=sys.stderr)
            return 2

    if dry_run:
        print(f"[semgrep-scan] DRY-RUN: semgrep --config {config} --config p/security-audit --error \"{target_desc}\"")
        return 0

    cmd = [
        executable,
        "--config", config,
        "--config", "p/security-audit",
        "--error",
        *targets,
    ]
    print(f"[semgrep-scan] Executing on: {target_desc}")
    try:
        proc = subprocess.run(cmd, check=False)
        return proc.returncode
    except Exception as exc:
        print(f"[semgrep-scan] Execution failed: {exc}", file=sys.stderr)
        return 1


def run_checkov(
    target_path: Path,
    dry_run: bool = False,
    strict: bool = False,
    files: Optional[list[Path]] = None,
) -> int:
    """Run Checkov IaC scan or dry-run."""
    executable = check_tool_installed("checkov")
    target_desc = f"{len(files)} archivo(s) IaC" if files else str(target_path)

    if not executable:
        print("[checkov-scan] Checkov is not installed in current environment.")
        if dry_run or not strict:
            print(f"[checkov-scan] DRY-RUN: would execute -> checkov -d \"{target_desc}\" --quiet --compact")
            print("[checkov-scan] Install with: pip install checkov")
            return 0
        else:
            print("[checkov-scan] ERROR: Checkov missing and strict mode enabled.", file=sys.stderr)
            return 2

    if dry_run:
        print(f"[checkov-scan] DRY-RUN: checkov -d \"{target_desc}\" --quiet --compact")
        return 0

    # Windows checkov.cmd runs the PATH python, not the venv's: use the module when we have it
    launcher = [sys.executable, "-m", "checkov.main"] if importlib.util.find_spec("checkov") else [executable]
    if files:
        target_args: list[str] = []
        for f in files:
            target_args.extend(["-f", str(f)])
    else:
        target_args = ["-d", str(target_path)]
    cmd = [
        *launcher,
        *target_args,
        "--quiet",
        "--compact",
    ]
    print(f"[checkov-scan] Executing on: {target_desc}")
    try:
        proc = subprocess.run(cmd, check=False)
        return proc.returncode
    except Exception as exc:
        print(f"[checkov-scan] Execution failed: {exc}", file=sys.stderr)
        return 1


def checkov_applies(project_root: Path) -> bool:
    """Checkov only makes sense with IaC: reuse the skill spec's applies_when (project copy wins)."""
    spec = project_root / AOS_DIR_NAME / "skills" / "specs" / "checkov-scan.md"
    return skill_applies(spec if spec.exists() else TEMPLATES_DIR / "skills" / "specs" / "checkov-scan.md", project_root)


_IAC_EXTS = {".tf", ".bicep", ".yml", ".yaml"}
_IAC_NAMES = {"dockerfile", "chart.yaml", "kustomization.yaml", "ansible.cfg"}


def _is_iac_file(path: Path) -> bool:
    name = path.name.lower()
    if name in _IAC_NAMES or name.endswith(".dockerfile"):
        return True
    if path.suffix.lower() in _IAC_EXTS:
        rel = str(path).replace("\\", "/").lower()
        if path.suffix.lower() in (".tf", ".bicep"):
            return True
        return any(k in rel for k in (".github/workflows/", "k8s/", "helm/", "infra/", "manifests/", "playbook", "serverless", "template.yaml"))
    return False


def run_security_scans(
    target_path: Path,
    tool: str = "all",
    dry_run: bool = False,
    strict: bool = False,
    changed_only: bool = False,
) -> int:
    """Run requested security scans and return combined status."""
    configure_utf8_output()
    target_path = target_path.resolve()
    changed = get_changed_files(target_path) if changed_only else None

    card = Card("Seguridad", target_path.name)
    card.field("Ruta", dim(str(target_path)))
    card.field("Herramienta", bold(tool))
    mode_label = "dry-run" if dry_run else "análisis activo"
    if changed_only:
        mode_label += f" (solo cambios: {len(changed) if changed is not None else 'full'})"
    card.field("Modo", yellow(mode_label) if dry_run else mode_label)
    card.empty()
    card.line(bold("Escaneos de seguridad:"))

    overall_code = 0

    if tool in ("all", "semgrep"):
        if changed_only and changed == []:
            card.line(f"  {badge_skip('SKIPPED')}  {bold('SEMGREP'):<10} {dim('sin archivos modificados')}")
        else:
            code = run_semgrep(target_path, dry_run=dry_run, strict=strict, files=changed)
            if code != 0:
                overall_code = code
                card.line(f"  {badge_fail('FAILED')}   {bold('SEMGREP'):<10} código {code}")
            elif dry_run or not check_tool_installed("semgrep"):
                card.line(f"  {badge_info('DRY-RUN')}  {bold('SEMGREP'):<10} {dim('simulado o no instalado')}")
            else:
                card.line(f"  {badge_pass('PASSED')}   {bold('SEMGREP'):<10} {green('sin vulnerabilidades')}")

    iac_changed = [f for f in changed if _is_iac_file(f)] if changed is not None else None
    if tool == "all" and not checkov_applies(target_path):
        card.line(f"  {badge_skip('SKIPPED')}  {bold('CHECKOV'):<10} {dim('sin IaC detectada')}")
    elif changed_only and iac_changed == []:
        card.line(f"  {badge_skip('SKIPPED')}  {bold('CHECKOV'):<10} {dim('sin archivos IaC modificados')}")
    elif tool in ("all", "checkov"):
        code = run_checkov(target_path, dry_run=dry_run, strict=strict, files=iac_changed)
        if code != 0:
            if overall_code == 0:
                overall_code = code
            card.line(f"  {badge_fail('FAILED')}   {bold('CHECKOV'):<10} código {code}")
        elif dry_run or not check_tool_installed("checkov"):
            card.line(f"  {badge_info('DRY-RUN')}  {bold('CHECKOV'):<10} {dim('simulado o no instalado')}")
        else:
            card.line(f"  {badge_pass('PASSED')}   {bold('CHECKOV'):<10} {green('sin vulnerabilidades')}")

    card.empty()
    if overall_code == 0:
        card.field("Resultado", green(bold("✓ Escaneo completado sin fallos")))
    else:
        card.field("Resultado", red(bold(f"✖ Falló el análisis de seguridad (código {overall_code})")))

    print("\n" + card.render())
    return overall_code
