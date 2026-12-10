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
import subprocess
import sys
from pathlib import Path

CONFIG = Path(".aos") / "config.json"


def staged_files() -> list[str]:
    """Repo-relative paths staged for this commit (adds/copies/modifies/renames)."""
    try:
        out = subprocess.run(
            ["git", "diff", "--cached", "--name-only", "--diff-filter=ACMR"],
            capture_output=True, text=True, timeout=30, check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return []
    if out.returncode != 0:
        return []
    return [line.strip() for line in out.stdout.splitlines() if line.strip()]


def deny_paths() -> list[str]:
    try:
        data = json.loads(CONFIG.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return []
    paths = data.get("deny_paths") if isinstance(data, dict) else None
    return [str(p) for p in paths] if isinstance(paths, list) else []


def matches(path: str, pattern: str) -> bool:
    """A pattern matches the file name, the repo-relative path, or any directory segment (`x/`)."""
    if pattern.endswith("/"):
        return path.startswith(pattern) or f"/{pattern}" in path
    return fnmatch.fnmatch(path, pattern) or fnmatch.fnmatch(Path(path).name, pattern)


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
    patterns = deny_paths()
    hits = blocked(staged_files(), patterns)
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
    return run_verify()


if __name__ == "__main__":
    sys.exit(main())
