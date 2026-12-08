"""Deterministic diff-based risk routing (`aos risk`, ADR-008)."""
from __future__ import annotations

import json
import subprocess
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Sequence

from .constants import configure_utf8_output
from .ui import Card, badge_info, badge_pass, badge_warn, bold, dim, red, yellow

_HIGH_RISK_TOKENS = (
    ".aos/contracts/",
    "migrations/",
    "alembic/",
    "prisma/",
    ".github/workflows/",
    "dockerfile",
    "auth",
    "security",
    "crypto",
    "permission",
    "secret",
)
_HIGH_RISK_EXTS = {".tf", ".bicep", ".sql"}
_CODE_EXTS = {
    ".py", ".ts", ".tsx", ".js", ".jsx", ".go", ".rs", ".java", ".kt", ".cs", ".rb", ".php", ".tcss", ".css", ".html",
}
_UI_CLI_API_TOKENS = ("tui/", "cli.py", "api/", "routes/", "web/", "frontend/", "components/", ".tsx", ".jsx", ".html")


@dataclass(frozen=True)
class RiskAssessment:
    """Deterministic risk tier and recommended skills for current changes."""

    tier: str  # "0" | "1" | "4R"
    level: str  # "low" | "medium" | "high"
    changed_files: List[str] = field(default_factory=list)
    reasons: List[str] = field(default_factory=list)
    suggested_skills: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, object]:
        return asdict(self)


def _git_changed_relpaths(project_root: Path) -> List[str]:
    if not (project_root / ".git").exists():
        return []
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
        return []
    seen: List[str] = []
    for raw in (p1.stdout + "\n" + p2.stdout).splitlines():
        rel = raw.strip().replace("\\", "/")
        if rel and rel not in seen:
            seen.append(rel)
    return seen


def assess_diff_risk(
    project_root: Path,
    changed_files: Optional[Sequence[str]] = None,
) -> RiskAssessment:
    """Classify changed files into risk tiers (`0`, `1`, `4R`) and suggest skills."""
    rels = [f.replace("\\", "/") for f in (changed_files if changed_files is not None else _git_changed_relpaths(project_root))]
    if not rels:
        return RiskAssessment(tier="0", level="low", changed_files=[], reasons=["sin cambios detectados"], suggested_skills=[])

    reasons: List[str] = []
    skills: List[str] = []
    tier = "0"
    level = "low"

    code_areas: set[str] = set()
    touched_ui_cli_api = False
    has_code = False

    for rel in rels:
        low = rel.lower()
        suffix = Path(low).suffix
        is_test = low.startswith("tests/") or "/tests/" in low or Path(low).name.startswith("test_")
        is_doc = suffix in (".md", ".txt", ".rst")

        structural_high = any(
            tok in low
            for tok in (".aos/contracts/", "migrations/", "alembic/", "prisma/", ".github/workflows/", "dockerfile")
        )
        code_security_high = (not is_doc) and any(
            tok in low for tok in ("auth", "security", "crypto", "permission", "secret")
        )
        if structural_high or code_security_high or suffix in _HIGH_RISK_EXTS:
            tier = "4R"
            level = "high"
            reasons.append(f"área sensible: {rel}")

        if suffix in _CODE_EXTS and not is_test:
            has_code = True
            top = rel.split("/")[0] if "/" in rel else "."
            code_areas.add(top)
            if any(tok in low for tok in _UI_CLI_API_TOKENS):
                touched_ui_cli_api = True

    if len(code_areas) >= 3:
        tier = "4R"
        level = "high"
        reasons.append(f"cambio transversal ({len(code_areas)} áreas: {', '.join(sorted(code_areas))})")
        if "phased-delivery" not in skills:
            skills.append("phased-delivery")

    if tier == "0" and has_code:
        tier = "1"
        level = "medium"
        reasons.append("cambios en código fuente")

    if tier in ("1", "4R") and "adversarial-review" not in skills:
        skills.append("adversarial-review")
    if touched_ui_cli_api and "live-verify" not in skills:
        skills.append("live-verify")
    if not reasons:
        reasons.append("solo documentación o tests aislados")

    return RiskAssessment(
        tier=tier,
        level=level,
        changed_files=rels,
        reasons=reasons[:6],
        suggested_skills=skills,
    )


def run_risk(project_root: Path, as_json: bool = False) -> int:
    """CLI entrypoint for `aos risk`."""
    configure_utf8_output()
    root = project_root.resolve()
    res = assess_diff_risk(root)
    if as_json:
        print(json.dumps(res.to_dict(), ensure_ascii=False, indent=2))
        return 0

    card = Card("Riesgo", root.name)
    badge = badge_pass("TIER 0") if res.tier == "0" else (badge_info("TIER 1") if res.tier == "1" else badge_warn("TIER 4R"))
    level_color = dim(res.level) if res.tier == "0" else (yellow(res.level) if res.tier == "1" else red(bold(res.level)))
    card.field("Nivel", f"{badge} ({level_color})")
    card.field("Archivos", str(len(res.changed_files)))
    if res.reasons:
        card.field("Motivos", " · ".join(res.reasons))
    if res.suggested_skills:
        card.field("Skills", bold(", ".join(res.suggested_skills)))
    print(card.render())
    return 0
