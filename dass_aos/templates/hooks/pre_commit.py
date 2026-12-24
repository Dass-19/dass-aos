#!/usr/bin/env python3
"""DASS-AOS git hooks (pre-commit and pre-push share this script).

pre-commit (fast, every commit):
1. `deny_paths` from `.aos/config.json`: refuses to commit secrets (`.env`, keys, `.ssh/`...).
   A pattern starting with `!` is an exception (`!.env.example`).
   This one runs even when DASS-AOS is not installed in the current Python.
2. `aos verify --type lint`: linters only (seconds).

pre-push (`--push`, once per push): full `aos verify` (linters + tests), so broken code
never reaches the remote without paying the test suite on every commit.

`aos verify` is skipped with a message if DASS-AOS is missing, so a hook never blocks
for a tooling reason. Bypass (deliberate, not accidental): `--no-verify`.
"""
from __future__ import annotations

import fnmatch
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

CONFIG = Path(".aos") / "config.json"


def staged_files() -> list[str]:
    """Repo-relative paths staged for this commit (adds/copies/modifies/renames)."""
    try:
        out = subprocess.run(
            ["git", "-c", "core.quotepath=false", "diff", "--cached", "--name-only", "-z", "--diff-filter=ACMR"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return []
    if out.returncode != 0:
        return []
    return [entry for entry in out.stdout.split("\0") if entry]


def _load_config() -> dict:
    try:
        data = json.loads(CONFIG.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def deny_paths() -> list[str]:
    paths = _load_config().get("deny_paths")
    return [str(p) for p in paths] if isinstance(paths, list) else []


def protected_paths_config() -> tuple[list[str], str]:
    data = _load_config()
    raw_paths = data.get("protected_paths")
    paths = [str(p) for p in raw_paths] if isinstance(raw_paths, list) else []
    mode = str(data.get("protected_paths_mode") or "warn").strip().lower()
    if mode not in ("warn", "block"):
        mode = "warn"
    return paths, mode


def matches(path: str, pattern: str) -> bool:
    """A pattern matches the file name, the repo-relative path, or any directory segment (`x/`)."""
    norm_path = os.path.normcase(path.replace("\\", "/")).replace("\\", "/")
    norm_pat = os.path.normcase(pattern.replace("\\", "/")).replace("\\", "/")
    if norm_pat.endswith("/"):
        return norm_path.startswith(norm_pat) or f"/{norm_pat}" in norm_path
    return fnmatch.fnmatch(norm_path, norm_pat) or fnmatch.fnmatch(Path(norm_path).name, norm_pat)


def blocked(files: list[str], patterns: list[str]) -> list[tuple[str, str]]:
    allowed = [p[1:] for p in patterns if p.startswith("!")]
    denied = [p for p in patterns if not p.startswith("!")]
    return [
        (f, p) for f in files for p in denied
        if matches(f, p) and not any(matches(f, a) for a in allowed)
    ]


def run_verify(push: bool = False) -> int:
    if importlib.util.find_spec("dass_aos") is None:
        print("[DASS-AOS] dass-aos no esta instalado en este Python; se omite verify (pip install dass-aos).")
        return 0
    stage = "pre-push (lint + tests)" if push else "pre-commit (lint)"
    print(f"[DASS-AOS] Ejecutando verificacion {stage}...")
    cmd = [sys.executable, "-m", "dass_aos", "verify"] + ([] if push else ["--type", "lint"])
    res = subprocess.run(cmd, check=False)
    if res.returncode != 0:
        action = "pushear" if push else "commitear"
        print(f"[DASS-AOS] La verificacion fallo. Corrige los problemas antes de {action}.", file=sys.stderr)
    return res.returncode


def main(argv: list[str] | None = None) -> int:
    if "--push" in (sys.argv[1:] if argv is None else argv):
        return run_verify(push=True)
    files = staged_files()
    patterns = deny_paths()
    hits = blocked(files, patterns)
    if hits:
        print("[DASS-AOS] Commit bloqueado: hay archivos que no deben versionarse.", file=sys.stderr)
        for path, pattern in hits:
            print(f"  - {path} (coincide con '{pattern}' en deny_paths)", file=sys.stderr)
        print(
            "[DASS-AOS] Quita el archivo del stage (`git restore --staged <archivo>`), añádelo a .gitignore, "
            "o ajusta `deny_paths` en .aos/config.json.",
            file=sys.stderr,
        )
        return 1
    prot_patterns, prot_mode = protected_paths_config()
    prot_hits = blocked(files, prot_patterns)
    if prot_hits:
        label = "Commit bloqueado" if prot_mode == "block" else "Aviso"
        print(f"[DASS-AOS] {label}: cambios en rutas protegidas (`protected_paths`).", file=sys.stderr)
        for path, pattern in prot_hits:
            print(f"  - {path} (coincide con '{pattern}' en protected_paths)", file=sys.stderr)
        if prot_mode == "block":
            print(
                "[DASS-AOS] Revisa estos archivos o usa `protected_paths_mode: \"warn\"` / `--no-verify` si el cambio es intencional.",
                file=sys.stderr,
            )
            return 1
    return run_verify()


if __name__ == "__main__":
    sys.exit(main())
