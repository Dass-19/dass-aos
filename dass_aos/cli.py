"""Command Line Interface for DASS-AOS."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .bootstrap import init_project
from .constants import TOOL_FILES, VERSION, configure_utf8_output
from .deepseek import (
    DEFAULT_DEEPSEEK_MODEL,
    VALID_REASONING_EFFORTS,
    run_deepseek_balance,
    run_deepseek_chat,
    run_deepseek_env,
    run_deepseek_models,
)
from .generator import generate_client
from .doctor import run_doctor
from .memory import run_memory_refresh
from .plans import create_new_plan
from .rag import run_context
from .risk import run_risk
from .scanners import run_security_scans
from .specs import SPEC_KINDS, create_new_spec
from .status import run_status
from .native import ADAPTERS, get_adapter
from .native.antigravity import refresh_hook
from .native.manifest import native_source_hash
from .sync import sync_all_instructions
from .tui import run_tui
from .ui import Card, bold, cyan, dim, green, red, yellow
from .update import run_update
from .verifier import run_verification


def build_parser() -> argparse.ArgumentParser:
    """Build CLI argument parser."""
    parser = argparse.ArgumentParser(
        prog="aos",
        description=f"DASS-AOS — Agent Operating System (v{VERSION})",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"DASS-AOS {VERSION}",
    )

    subparsers = parser.add_subparsers(dest="command", required=True)

    # 1. init
    init_p = subparsers.add_parser("init", help="Initialize DASS-AOS for the AI tools you use")
    init_p.add_argument(
        "tools", nargs="*",
        help=f"AI tools: {', '.join(TOOL_FILES)} (default: those already configured or detected in the repo)",
    )
    init_p.add_argument("--project-root", default=".", help="Root path of target project (default: current directory)")
    init_p.add_argument("--project-name", default=None, help="Name of the project (default: folder name)")
    init_p.add_argument("--force", action="store_true", help="Force overwrite existing configuration files")

    # 2. sync
    sync_p = subparsers.add_parser("sync", help="Synchronize CLAUDE.md, AGENTS.md, GEMINI.md, and editor rules")
    sync_p.add_argument("--project-root", default=".", help="Root path of target project (default: current directory)")

    native_p = subparsers.add_parser("native-hash", help="Print the source hash that adapt-native records in .aos/native/<tool>.json")
    native_p.add_argument("--project-root", default=".", help="Root path of target project (default: current directory)")

    adapt_p = subparsers.add_parser("adapt-native", help="Generate the native files of an AI tool from .aos/")
    adapt_p.add_argument("tool", help=f"Tool id: {', '.join(sorted(ADAPTERS))} (others: skill adapt-native)")
    adapt_p.add_argument("--project-root", default=".", help="Root path of target project (default: current directory)")
    adapt_p.add_argument("--dry-run", action="store_true", help="Show the changes without writing anything")
    adapt_p.add_argument("--yes", action="store_true", help="Also write hooks/permissions (sensitive config)")

    # 3. refresh
    refresh_p = subparsers.add_parser("refresh", help="Session-start hook: refresh gotchas and memory status")
    refresh_p.add_argument("--project-root", default=".", help="Root path of target project (default: current directory)")
    refresh_p.add_argument("--gotchas-limit", type=int, default=5, help="Number of recent gotchas to display")
    refresh_p.add_argument("--brief", action="store_true", help="Compact 5-10 line brief focused on active task")
    refresh_p.add_argument("--hook", choices=["antigravity"], help="Run as a tool hook: read its JSON on stdin, answer JSON")

    # 4. scan
    scan_p = subparsers.add_parser("scan", help="Run Semgrep and Checkov security scans")
    scan_p.add_argument("--project-root", default=".", help="Directory to scan (default: current directory)")
    scan_p.add_argument("--tool", choices=["all", "semgrep", "checkov"], default="all", help="Tool to execute")
    scan_p.add_argument("--dry-run", action="store_true", help="Run in dry-run simulation mode")
    scan_p.add_argument("--strict", action="store_true", help="Exit with error if security tools are missing")
    scan_p.add_argument("--changed", action="store_true", help="Scan only git-modified/untracked files")

    # 5. verify
    verify_p = subparsers.add_parser("verify", help="Run project linters, tests, and migration checks")
    verify_p.add_argument("--project-root", default=".", help="Target project root (default: current directory)")
    verify_p.add_argument("--type", choices=["all", "lint", "test", "migration"], default="all", help="Verification type")
    verify_p.add_argument("--strict", action="store_true", help="Fail if no command is configured")
    verify_p.add_argument("--compact", action="store_true", help="Suppress noisy command output unless a check fails")

    # 6. generate-client
    gen_p = subparsers.add_parser("generate-client", help="Generate typed client stubs from OpenAPI contract")
    gen_p.add_argument("--contract", required=True, help="Path to OpenAPI spec (YAML or JSON)")
    gen_p.add_argument("--output", default="generated-client", help="Destination directory")
    gen_p.add_argument(
        "--generator",
        choices=["generic", "openapi-typescript", "openapi-generator", "datamodel-codegen"],
        default="generic",
        help="Client generator tool",
    )
    gen_p.add_argument("--language", default=None, help="Target language for openapi-generator")

    # 7. plan
    plan_p = subparsers.add_parser("plan", help="Manage task execution plans")
    plan_subparsers = plan_p.add_subparsers(dest="plan_command", required=True)
    plan_new_p = plan_subparsers.add_parser("new", help="Instantiate a new plan from template")
    plan_new_p.add_argument(
        "template",
        choices=["feature", "bugfix", "refactor", "security"],
        help="Template to base new plan on",
    )
    plan_new_p.add_argument("--title", required=True, help="Short descriptive title of the task")
    plan_new_p.add_argument("--project-root", default=".", help="Project root directory")

    # 8. spec
    spec_p = subparsers.add_parser("spec", help="Manage product/technical requirement documents (PRD/TRD)")
    spec_subparsers = spec_p.add_subparsers(dest="spec_command", required=True)
    spec_new_p = spec_subparsers.add_parser("new", help="Create a new PRD or TRD from template")
    spec_new_p.add_argument("kind", choices=list(SPEC_KINDS), help="prd (what/why) or trd (how)")
    spec_new_p.add_argument("--title", required=True, help="Feature title; the TRD reuses the PRD number")
    spec_new_p.add_argument("--project-root", default=".", help="Project root directory")

    # 9. doctor
    doctor_p = subparsers.add_parser("doctor", help="Read-only audit of the agent harness loaded from .aos/")
    doctor_p.add_argument("--project-root", default=".", help="Project root directory")
    doctor_p.add_argument("--strict", action="store_true", help="Exit 1 when there are error-level findings")

    # 10. status
    status_p = subparsers.add_parser("status", help="State of the work derived from files: Working/Checking/Ready/Needs decision")
    status_p.add_argument("--project-root", default=".", help="Project root directory")
    status_p.add_argument("--json", action="store_true", help="Machine-readable output")

    # 11. update
    update_p = subparsers.add_parser("update", help="Upgrade project .aos/ state, templates, hooks, and skills to current DASS-AOS version")
    update_p.add_argument("--project-root", default=".", help="Project root directory (default: current directory)")

    # 12. context
    ctx_p = subparsers.add_parser("context", help="Retrieve relevant .aos/ knowledge for a query or active task")
    ctx_p.add_argument("query", nargs="?", default=None, help="Search query (defaults to next pending task in active plan)")
    ctx_p.add_argument("--project-root", default=".", help="Project root directory (default: current directory)")
    ctx_p.add_argument("--kind", choices=["gotcha", "lesson", "decision", "spec", "contract", "plan"], default=None, help="Filter by artifact kind")
    ctx_p.add_argument("--limit", type=int, default=5, help="Maximum chunks to return (default: 5)")
    ctx_p.add_argument("--reindex", action="store_true", help="Force full rebuild of .aos/.cache/context.db")
    ctx_p.add_argument("--fast", action="store_true", help="Lexical FTS-only mode (skip loading embedding model)")
    ctx_p.add_argument("--max-tokens", type=int, default=800, help="Approximate token budget for results (default: 800)")
    ctx_p.add_argument("--verbose", action="store_true", help="Include raw ranking scores in Markdown output")
    ctx_p.add_argument("--json", action="store_true", help="Machine-readable JSON output")

    # 13. tui
    tui_p = subparsers.add_parser("tui", help="Launch real-time interactive TUI dashboard for .aos/, Git, and agents")
    tui_p.add_argument("--project-root", default=".", help="Project root directory (default: current directory)")
    tui_p.add_argument("--interval", type=float, default=1.5, help="Auto-refresh interval in seconds (default: 1.5)")
    tui_p.add_argument("--compact", action="store_true", help="Start TUI in compact minimal layout")

    # 14. risk
    risk_p = subparsers.add_parser("risk", help="Assess diff risk tier (0 / 1 / 4R) and suggested skills")
    risk_p.add_argument("--project-root", default=".", help="Project root directory (default: current directory)")
    risk_p.add_argument("--json", action="store_true", help="Machine-readable JSON output")

    # 15. deepseek
    ds_p = subparsers.add_parser("deepseek", help="Interact with the DeepSeek API (models, balance, chat, Claude Code env)")
    ds_sub = ds_p.add_subparsers(dest="deepseek_command", required=True)

    ds_models = ds_sub.add_parser("models", help="Show official DeepSeek models/pricing (or query live /models)")
    ds_models.add_argument("--live", action="store_true", help="Query live GET https://api.deepseek.com/models")
    ds_models.add_argument("--json", action="store_true", help="Machine-readable JSON output")

    ds_bal = ds_sub.add_parser("balance", help="Query DeepSeek account balance (GET /user/balance)")
    ds_bal.add_argument("--json", action="store_true", help="Machine-readable JSON output")

    ds_env = ds_sub.add_parser("env", help="Print Anthropic-compatible env vars for Claude Code on DeepSeek")
    ds_env.add_argument("--model", default=DEFAULT_DEEPSEEK_MODEL, help="DeepSeek model id (default: deepseek-flash)")
    ds_env.add_argument("--json", action="store_true", help="Machine-readable JSON output")

    ds_chat = ds_sub.add_parser("chat", help="Send a prompt to DeepSeek Chat Completions API")
    ds_chat.add_argument("prompt", help="User prompt to send")
    ds_chat.add_argument("--project-root", default=".", help="Project root directory (for .aos/config.json and RAG context)")
    ds_chat.add_argument("--model", default=None, help="Model id (deepseek-flash | deepseek-v4-pro)")
    ds_chat.add_argument("--system", default=None, help="Optional system instruction")
    ds_chat.add_argument("--effort", choices=list(VALID_REASONING_EFFORTS), default=None, help="Thinking reasoning_effort")
    ds_chat.add_argument("--no-thinking", action="store_true", help="Disable thinking mode")
    ds_chat.add_argument("--max-tokens", type=int, default=None, help="Maximum output tokens (up to 393216)")
    ds_chat.add_argument("--with-context", action="store_true", help="Inject relevant .aos/ RAG context automatically")
    ds_chat.add_argument("--show-reasoning", action="store_true", help="Print reasoning_content before final answer")
    ds_chat.add_argument("--json", action="store_true", help="Machine-readable JSON output")

    return parser


def main(argv: list[str] | None = None) -> int:
    """CLI execution entrypoint."""
    configure_utf8_output()
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        if args.command == "init":
            root = Path(args.project_root).resolve()
            res = init_project(root, project_name=args.project_name, force=args.force, tools=args.tools, native=True)
            card = Card("Inicialización", res["project_name"])
            card.field("Ruta", dim(str(res["project_root"])))
            card.field("Herramientas", bold(", ".join(res["tools"])))
            card.empty()
            card.line(bold("Archivos e instrucciones:"))
            for fname, action in res["sync_results"].items():
                badge = green("✓ " + action) if "ACTUALIZADO" in action else dim("· " + action)
                card.line(f"  {badge:<22} {bold(fname)}")
            for tool, lines in res["native_results"].items():
                card.empty()
                card.line(bold(f"Adaptaciones nativas ({tool}):"))
                if not lines:
                    card.line(f"  {green('✓')} al día")
                for line in lines:
                    card.line(f"  · {line}")
                if any("PENDIENTE" in line for line in lines):
                    card.line(f"  {yellow('▲')} Aplica los hooks pendientes con: `aos adapt-native {tool} --yes`")
            card.empty()
            card.line(f"  {cyan('▶')} {bold('Siguiente paso:')} ejecuta {yellow(bold('aos refresh'))} al inicio de cada sesión del agente.")
            print(card.render())
            return 0

        elif args.command == "sync":
            root = Path(args.project_root).resolve()
            res = sync_all_instructions(root)
            card = Card("Sync", root.name)
            card.field("Ruta", dim(str(root)))
            card.empty()
            card.line(bold("Instrucciones y herramientas:"))
            for fname, action in res.items():
                if "ACTUALIZADO" in action:
                    action_badge = green("✓ " + action)
                elif "SIN CAMBIOS" in action:
                    action_badge = dim("· " + action)
                elif "OMITIDO" in action:
                    action_badge = yellow("▲ " + action)
                elif "DESACTUALIZADO" in action:
                    action_badge = red("✖ " + action)
                else:
                    action_badge = action
                card.line(f"  {action_badge:<22} {bold(fname)}")
            card.empty()
            updated_count = sum(1 for a in res.values() if "ACTUALIZADO" in a)
            card.field("Resultado", green(bold(f"✓ {updated_count} archivo(s) actualizados")) if updated_count else dim("todo al día, sin cambios"))
            print(card.render())
            return 0

        elif args.command == "native-hash":
            print(native_source_hash(Path(args.project_root).resolve()))
            return 0

        elif args.command == "adapt-native":
            adapter = get_adapter(args.tool, Path(args.project_root).resolve())
            changes = adapter.run(dry_run=args.dry_run, yes=args.yes)
            card = Card("Adapt Native", args.tool)
            card.field("Herramienta", bold(args.tool))
            card.field("Modo", yellow("dry-run (simulación)") if args.dry_run else "aplicar cambios")
            card.empty()
            if not changes and not adapter.warnings:
                card.line(f"  {green('✓')} {args.tool} al día, sin cambios necesarios.")
            else:
                if changes:
                    card.line(bold("Cambios aplicados:"))
                    for line in changes:
                        if line.startswith("creado:"):
                            card.line(f"  {green('✓')} {line}")
                        elif line.startswith("actualizado:") or line.startswith("fusionado:"):
                            card.line(f"  {cyan('↻')} {line}")
                        elif "PENDIENTE" in line:
                            card.line(f"  {yellow('▲')} {line}")
                        else:
                            card.line(f"  · {line}")
                if adapter.warnings:
                    card.empty()
                    card.line(bold("Avisos:"))
                    for w in adapter.warnings:
                        card.line(f"  {yellow('▲')} {w}")
            card.empty()
            card.field("Resultado", green(bold(f"✓ {len(changes)} cambio(s) aplicados")) if changes else dim("al día"))
            print(card.render())
            return 0

        elif args.command == "refresh":
            root = Path(args.project_root).resolve()
            if args.hook:
                try:
                    stdin = sys.stdin.buffer.read()
                except (OSError, ValueError, AttributeError):
                    stdin = b""
                print(refresh_hook(root, stdin))
                return 0
            run_memory_refresh(root, gotchas_limit=args.gotchas_limit, brief=args.brief)
            return 0

        elif args.command == "scan":
            root = Path(args.project_root).resolve()
            return run_security_scans(
                root,
                tool=args.tool,
                dry_run=args.dry_run,
                strict=args.strict,
                changed_only=args.changed,
            )

        elif args.command == "verify":
            root = Path(args.project_root).resolve()
            return run_verification(root, check_type=args.type, strict=args.strict, compact=args.compact)

        elif args.command == "generate-client":
            contract = Path(args.contract).resolve()
            output = Path(args.output).resolve()
            return generate_client(
                contract_path=contract,
                output_dir=output,
                generator=args.generator,
                language=args.language,
            )

        elif args.command == "plan":
            if args.plan_command == "new":
                root = Path(args.project_root).resolve()
                create_new_plan(root, template_type=args.template, title=args.title)
                return 0

        elif args.command == "spec":
            if args.spec_command == "new":
                root = Path(args.project_root).resolve()
                create_new_spec(root, kind=args.kind, title=args.title)
                return 0

        elif args.command == "doctor":
            root = Path(args.project_root).resolve()
            return run_doctor(root, strict=args.strict)

        elif args.command == "status":
            root = Path(args.project_root).resolve()
            return run_status(root, as_json=args.json)

        elif args.command == "update":
            root = Path(args.project_root).resolve()
            return run_update(root)

        elif args.command == "context":
            root = Path(args.project_root).resolve()
            run_context(
                root,
                query=args.query,
                kind=args.kind,
                limit=args.limit,
                reindex=args.reindex,
                fast=args.fast,
                max_tokens=args.max_tokens,
                verbose=args.verbose,
                as_json=args.json,
            )
            return 0

        elif args.command == "tui":
            root = Path(args.project_root).resolve()
            return run_tui(root, interval=args.interval, compact=args.compact)

        elif args.command == "risk":
            root = Path(args.project_root).resolve()
            return run_risk(root, as_json=args.json)

        elif args.command == "deepseek":
            if args.deepseek_command == "models":
                return run_deepseek_models(live=args.live, as_json=args.json)
            if args.deepseek_command == "balance":
                return run_deepseek_balance(as_json=args.json)
            if args.deepseek_command == "env":
                return run_deepseek_env(model=args.model, as_json=args.json)
            if args.deepseek_command == "chat":
                root = Path(args.project_root).resolve()
                return run_deepseek_chat(
                    root,
                    args.prompt,
                    model=args.model,
                    system=args.system,
                    thinking=False if args.no_thinking else None,
                    reasoning_effort=args.effort,
                    max_tokens=args.max_tokens,
                    with_context=args.with_context,
                    show_reasoning=args.show_reasoning,
                    as_json=args.json,
                )

    except Exception as exc:
        print(f"[aos ERROR]: {exc}", file=sys.stderr)
        return 1

    return 0


if __name__ == "__main__":
    sys.exit(main())
