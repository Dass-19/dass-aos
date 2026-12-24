"""Verification engine for linting, testing, and database migrations."""
from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple, Union

from .constants import AOS_DIR_NAME, configure_utf8_output
from .risk import _git_changed_relpaths
from .ui import (
    Card,
    badge_fail,
    badge_pass,
    badge_skip,
    bold,
    cyan,
    dim,
    green,
    red,
)


def load_project_config(project_root: Path) -> Dict[str, Optional[str]]:
    """Load configuration from .aos/config.json if present (handles UTF-8 BOM)."""
    config_file = project_root / AOS_DIR_NAME / "config.json"
    if config_file.exists():
        try:
            data = json.loads(config_file.read_text(encoding="utf-8-sig"))
            return data if isinstance(data, dict) else {}
        except Exception:
            pass
    return {}


def detect_stack_commands(project_root: Path) -> Dict[str, Optional[str]]:
    """Infer common lint/test commands based on project indicators."""
    inferred = {
        "lint_command": None,
        "test_command": None,
        "migration_command": None,
    }

    # Node.js
    pkg_json = project_root / "package.json"
    if pkg_json.exists():
        try:
            data = json.loads(pkg_json.read_text(encoding="utf-8"))
            scripts = data.get("scripts", {})
            if "lint" in scripts:
                inferred["lint_command"] = "npm run lint"
            if "test" in scripts:
                inferred["test_command"] = "npm test"
        except Exception:
            pass

    # Python
    if not inferred["test_command"]:
        if (project_root / "pyproject.toml").exists() or (project_root / "setup.py").exists() or (project_root / "tests").exists():
            inferred["test_command"] = "python -m unittest discover -b -s tests -p \"test_*.py\""
            inferred["lint_command"] = "ruff check ."

    # Rust
    if (project_root / "Cargo.toml").exists():
        inferred["lint_command"] = "cargo clippy"
        inferred["test_command"] = "cargo test"

    # Go
    if (project_root / "go.mod").exists():
        inferred["lint_command"] = "go vet ./..."
        inferred["test_command"] = "go test ./..."

    return inferred


def _is_test_relpath(rel: str) -> bool:
    low = rel.lower()
    name = Path(low).name
    return (
        name.startswith("test_") and low.endswith(".py")
        or name.endswith("_test.py")
        or name.endswith("_test.go")
        or ".test." in name
        or ".spec." in name
    )


def find_related_tests(project_root: Path, changed_files: Sequence[str]) -> List[str]:
    """Map changed repository files to existing related test files without guessing non-existent paths."""
    found: List[str] = []
    seen: set[str] = set()

    def _add(path: Path) -> None:
        if not path.is_file():
            return
        try:
            rel = path.resolve().relative_to(project_root.resolve()).as_posix()
        except ValueError:
            return
        if rel not in seen:
            seen.add(rel)
            found.append(rel)

    for raw in changed_files:
        rel = raw.replace("\\", "/").strip()
        if not rel:
            continue
        p = project_root / rel
        if _is_test_relpath(rel):
            _add(p)
            continue
        stem = p.stem
        suffix = p.suffix.lower()
        if suffix == ".py":
            candidates = [
                project_root / "tests" / f"test_{stem}.py",
                project_root / "tests" / f"{stem}_test.py",
                p.with_name(f"test_{stem}.py"),
                p.with_name(f"{stem}_test.py"),
            ]
            if len(p.parts) >= 2:
                parent_rel = p.relative_to(project_root).parent
                candidates.append(project_root / "tests" / parent_rel / f"test_{stem}.py")
            for cand in candidates:
                _add(cand)
        elif suffix in (".ts", ".tsx", ".js", ".jsx"):
            for tag in (".test", ".spec"):
                _add(p.with_name(f"{stem}{tag}{suffix}"))
                _add(project_root / "tests" / f"{stem}{tag}{suffix}")
        elif suffix == ".go":
            _add(p.with_name(f"{stem}_test.go"))
    return found


def _unittest_target(token: str) -> str:
    norm = token.replace("\\", "/")
    while norm.startswith("./"):
        norm = norm[2:]
    if norm.endswith(".py") and ("/" in norm or norm.startswith("test_")):
        return norm[:-3].replace("/", ".")
    return norm


def _split_tokens(raw: str) -> List[str]:
    try:
        tokens = shlex.split(raw, posix=(os.name != "nt"))
    except ValueError:
        tokens = raw.split()
    out: List[str] = []
    for tok in tokens:
        if len(tok) >= 2 and tok[0] == tok[-1] and tok[0] in ('"', "'"):
            tok = tok[1:-1]
        out.append(tok)
    return out


def _format_cmd_display(cmd: Union[str, Sequence[str]]) -> str:
    if isinstance(cmd, str):
        return cmd
    return " ".join(f'"{t}"' if any(c.isspace() for c in t) else t for t in cmd)


def _go_package_targets(tokens: Sequence[str]) -> List[str]:
    out: List[str] = []
    for tok in tokens:
        norm = tok.replace("\\", "/")
        if norm.endswith(".go") and not norm.endswith("/..."):
            parent = Path(norm).parent.as_posix()
            pkg = "." if parent in ("", ".") else f"./{parent.lstrip('./')}"
            if pkg not in out:
                out.append(pkg)
        elif tok not in out:
            out.append(tok)
    return out


def build_scoped_test_argv(
    project_root: Path,
    base_cmd: Optional[str],
    tests: Optional[str] = None,
    changed_only: bool = False,
) -> Tuple[Optional[List[str]], Optional[str]]:
    """Build an isolated argv list (`shell=False`) for a phase gate; returns `(argv, skip_reason)`."""
    if not tests and not changed_only:
        return (_split_tokens(base_cmd) if base_cmd else None), None

    if tests and tests.strip():
        target_tokens = _split_tokens(tests.strip())
    elif changed_only:
        changed = _git_changed_relpaths(project_root)
        target_tokens = find_related_tests(project_root, changed)
        if not target_tokens:
            return None, "sin tests relacionados a los cambios"
    else:
        return None, "sin targets de test especificados"

    if not target_tokens:
        return None, "sin targets de test especificados"

    if not base_cmd:
        return target_tokens, None

    low = base_cmd.lower()
    if "unittest" in low:
        prefix = ["python", "-m", "unittest"]
        for marker in ("python3 -m unittest", "py -m unittest", "python -m unittest"):
            if marker in low:
                prefix = _split_tokens(base_cmd[: low.index(marker) + len(marker)])
                break
        return prefix + [_unittest_target(tok) for tok in target_tokens], None

    if "pytest" in low:
        idx = low.index("pytest")
        prefix = _split_tokens(base_cmd[: idx + len("pytest")])
        return prefix + target_tokens, None

    base_tokens = _split_tokens(base_cmd)
    if low.startswith("npm test") or low.startswith("npm run test"):
        return base_tokens + ["--"] + target_tokens, None

    if "vitest" in low or "jest" in low:
        return base_tokens + target_tokens, None

    if low.startswith("go test"):
        return ["go", "test"] + _go_package_targets(target_tokens), None

    if low.startswith("cargo test"):
        return ["cargo", "test"] + target_tokens, None

    return base_tokens + target_tokens, None


def build_scoped_test_command(
    project_root: Path,
    base_cmd: Optional[str],
    tests: Optional[str] = None,
    changed_only: bool = False,
) -> Tuple[Optional[str], Optional[str]]:
    """String representation wrapper around `build_scoped_test_argv`."""
    argv, skip = build_scoped_test_argv(project_root, base_cmd, tests=tests, changed_only=changed_only)
    if argv is None:
        return None, skip
    return _format_cmd_display(argv), None


def run_verification(
    project_root: Path,
    check_type: str = "all",
    strict: bool = False,
    compact: bool = False,
    tests: Optional[str] = None,
    changed_only: bool = False,
) -> int:
    """Run verification checks and report status.

    Use `tests` or `changed_only` for isolated phase gates; omit both to run the full suite.
    """
    configure_utf8_output()
    project_root = project_root.resolve()
    config = load_project_config(project_root)
    inferred = detect_stack_commands(project_root)
    scoped = bool(tests or changed_only)

    scope_label = check_type
    if tests:
        scope_label = f"{check_type} (tests: {tests})"
    elif changed_only:
        scope_label = f"{check_type} (changed)"

    card = Card("Verificación", project_root.name)
    card.field("Ruta", dim(str(project_root)))
    card.field("Alcance", bold(scope_label))
    card.empty()
    card.line(bold("Comprobaciones del proyecto:"))

    overall_code = 0
    if check_type == "all":
        checks = ["lint", "test"] if scoped else ["lint", "test", "migration"]
    else:
        checks = [check_type]

    for check in checks:
        key = f"{check}_command"
        raw_cmd = config.get(key) or inferred.get(key)
        run_target: Optional[Union[str, List[str]]] = raw_cmd
        use_shell = True

        if check == "test" and scoped:
            if not raw_cmd and not tests:
                card.line(f"  {badge_skip('SKIPPED')}  {bold(check.upper()):<10} {dim('sin comando configurado')}")
                if strict:
                    overall_code = 1
                continue
            argv, skip_reason = build_scoped_test_argv(
                project_root, raw_cmd, tests=tests, changed_only=changed_only
            )
            if skip_reason:
                card.line(f"  {badge_skip('SKIPPED')}  {bold(check.upper()):<10} {dim(skip_reason)}")
                continue
            run_target = argv
            use_shell = False

        if not run_target:
            card.line(f"  {badge_skip('SKIPPED')}  {bold(check.upper()):<10} {dim('sin comando configurado')}")
            if strict:
                overall_code = 1
            continue

        display_cmd = _format_cmd_display(run_target)
        exe = (run_target[0] if isinstance(run_target, list) else _split_tokens(run_target)[0]).strip('"')
        if shutil.which(exe) is None:
            card.line(f"  {badge_skip('SKIPPED')}  {bold(check.upper()):<10} {dim(f'herramienta no instalada ({exe})')}")
            if strict:
                overall_code = 1
            continue

        if not compact:
            print(f"\n{bold(cyan('▶'))} {bold(f'[{check.upper()}]')} {dim(display_cmd)}")
        try:
            proc = subprocess.run(
                run_target,
                shell=use_shell,
                cwd=str(project_root),
                check=False,
                capture_output=compact,
                text=compact,
                encoding="utf-8" if compact else None,
                errors="replace" if compact else None,
            )
            if proc.returncode != 0:
                if compact:
                    combined = ((proc.stdout or "") + "\n" + (proc.stderr or "")).splitlines()
                    tail = [ln for ln in combined if ln.strip()][-40:]
                    if tail:
                        print(f"\n{bold(red('✖'))} {bold(f'[{check.upper()}]')} (últimas {len(tail)} líneas):")
                        print("\n".join(tail))
                card.line(f"  {badge_fail('FAILED')}   {bold(check.upper()):<10} {red(f'código {proc.returncode}')} — {dim(display_cmd)}")
                overall_code = proc.returncode
            else:
                card.line(f"  {badge_pass('PASSED')}   {bold(check.upper()):<10} {green('exitoso')} — {dim(display_cmd)}")
        except Exception as exc:
            card.line(f"  {badge_fail('ERROR')}    {bold(check.upper()):<10} {exc}")
            overall_code = 1

    card.empty()
    if overall_code == 0:
        card.field("Resultado", green(bold("✓ Todas las comprobaciones pasaron")))
    else:
        card.field("Resultado", red(bold(f"✖ Fallaron comprobaciones (código {overall_code})")))

    try:
        from .risk import assess_diff_risk

        risk = assess_diff_risk(project_root)
        if risk.tier != "0" and risk.suggested_skills:
            skills_txt = ", ".join(risk.suggested_skills)
            card.field("Riesgo diff", f"tier {risk.tier} ({risk.level}) → {skills_txt}")
    except Exception:
        pass

    print("\n" + card.render())
    return overall_code
