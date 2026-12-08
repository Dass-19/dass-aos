"""Textual TUI application for DASS-AOS (`aos tui`)."""
from __future__ import annotations

import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from rich.text import Text
from textual import on, work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.css.query import NoMatches
from textual.screen import ModalScreen
from textual.widgets import (
    Button,
    DataTable,
    Input,
    Markdown,
    RichLog,
    Select,
    Static,
    TabbedContent,
    TabPane,
)

from ..constants import VERSION
from ..telemetry import (
    AgentActivityItem,
    AgentSessionInfo,
    AgentTaskInfo,
    GitFileChange,
    LiveEvent,
    TelemetrySnapshot,
    collect_telemetry,
    diff_snapshots,
    read_git_file_diff,
)
from .controller import AlertDispatcher, SessionController
from .pty_terminal import AgentTerminalWidget, PtySession, detect_terminal_agent_state
from .widgets import (
    brand_lockup_compact,
    agent_badge,
    classify_diff_kind,
    compact_age,
    detect_diff_language,
    diff_stats,
    format_activity_row,
    format_diff_lines,
    format_git_commit_line,
    status_text,
    format_output_line,
    format_kpi_agents,
    format_kpi_git,
    format_kpi_health,
    format_kpi_plan,
    format_kpi_tok_cache,
    format_kpi_tok_context,
    format_kpi_tok_input,
    format_kpi_tok_output,
    format_live_event,
    format_pulse_and_distribution,
    format_rtk_gain_banner,
    format_session_detail_summary,
    format_subagent_graph,
    format_task_detail_lines,
    format_task_log_header,
    format_task_row_cells,
    format_tokens_compact,
    state_badge,
    token_bar,
)

_SLOW_CHECK_INTERVAL_SECONDS = 10.0
_IDLE_GIT_INTERVAL_SECONDS = 5.0
_THEMES = ("theme-cyan", "theme-emerald", "theme-violet")


def _cell_sig(cell: Any) -> str:
    return cell.plain if isinstance(cell, Text) else str(cell)


class HelpScreen(ModalScreen[Optional[str]]):
    """Interactive Command & Controls Menu modal (`?` / `F1`)."""

    BINDINGS = [
        Binding("escape", "close_menu", "Cerrar"),
        Binding("question_mark", "close_menu", "Cerrar"),
        Binding("f1", "close_menu", "Cerrar"),
        Binding("q", "close_menu", "Cerrar"),
    ]

    _ACTION_BUTTONS: Tuple[Tuple[str, str, str], ...] = (
        ("btn-menu-pause", "|| Pausar / Reanudar", "toggle_pause"),
        ("btn-menu-zoom", "▣ Zoom Panel Activo", "toggle_zoom"),
        ("btn-menu-refresh", "↻ Refrescar Ahora", "refresh_now"),
        ("btn-menu-mute", "× Mute Alertas / Voz", "toggle_mute"),
        ("btn-menu-theme", "◆ Cambiar Tema", "cycle_theme"),
        ("btn-menu-new", "+ Nueva Sesión", "open_new_session_modal"),
        ("btn-menu-verify", "✓ aos verify (v)", "run_verify"),
        ("btn-menu-scan", "▲ aos scan (s)", "run_scan"),
        ("btn-menu-update", "↑ aos update (u)", "run_update"),
        ("btn-menu-doctor", "● aos doctor", "run_doctor"),
        ("btn-menu-quit", "× Salir de TUI (q)", "quit"),
    )

    def action_close_menu(self) -> None:
        self.dismiss(None)

    def _build_shortcuts_renderable(self) -> Text:
        sections = (
            ("Navegación", "#d9b15f", (
                ("1..6", "Cambiar de pestaña"),
                ("↑ / ↓", "Mover cursor y previsualizar"),
                ("Enter", "Abrir CLI en PTY / seleccionar"),
                ("z / ^Z", "Zoom panel (Ctrl+Z / F10 en PTY)"),
                ("Ctrl+G", "Salir de Modo Terminal PTY"),
            )),
            ("Control en Vivo", "#8aa8cc", (
                ("Space", "Pausar / reanudar monitoreo"),
                ("r", "Forzar refresco completo"),
                ("m", "Silenciar alertas y voz (mute)"),
                ("t", "Cambiar tema visual"),
                ("Ctrl+P", "Paleta de comandos Textual"),
            )),
            ("Agentes & Voz", "#c46a6a", (
                ("n", "Nueva sesión de agente"),
                ("g", "Foco en Grafo de Subagentes"),
                ("k", "Detener proceso / PTY activo"),
                ("Esc", "Cortar locución de voz (TTS)"),
            )),
            ("Motor DASS-AOS", "#9aa59c", (
                ("v / s", "aos verify  ·  aos scan --dry-run"),
                ("u / y", "aos update  ·  aos sync"),
                ("f / q", "aos refresh  ·  Salir de la TUI"),
            )),
        )
        t = Text()
        for s_idx, (title, color, items) in enumerate(sections):
            if s_idx > 0:
                t.append("\n")
            t.append(f"◆ {title}\n", style=f"bold {color}")
            for key, desc in items:
                t.append(f" {key:<7}", style="bold #d9b15f on #142034")
                t.append(f"  {desc}\n", style="#cbd5e1")
        return t

    def compose(self) -> ComposeResult:
        box = Vertical(id="help-dialog")
        box.border_title = "▪▪▪▪  DASS·AOS · Menú de Controles"
        box.border_subtitle = "Clic en acción o pulsa atajo · Esc / ? / F1 cerrar"
        with box:
            with Horizontal(id="help-columns"):
                with VerticalScroll(id="help-keys-col"):
                    yield Static(self._build_shortcuts_renderable(), id="help-keys-content")
                with Vertical(id="help-actions-col"):
                    yield Static("◆ Acciones Rápidas", id="help-actions-title")
                    for bid, label, _ in self._ACTION_BUTTONS:
                        yield Button(label, id=bid, classes="menu-action-btn")

    @on(Button.Pressed)
    def handle_menu_button(self, event: Button.Pressed) -> None:
        bid = event.button.id
        for btn_id, _, action_name in self._ACTION_BUTTONS:
            if bid == btn_id:
                self.dismiss(action_name)
                return


class ZoomScreen(ModalScreen[Optional[str]]):
    """Fullscreen reader or interactive PTY modal (`z`) for logs, diffs, docs, or live CLI terminals."""

    BINDINGS = [
        Binding("escape", "dismiss", "Cerrar"),
        Binding("z", "dismiss", "Cerrar"),
        Binding("ctrl+z", "dismiss", "Cerrar"),
        Binding("alt+z", "dismiss", "Cerrar"),
        Binding("f10", "dismiss", "Cerrar"),
        Binding("q", "dismiss", "Cerrar"),
    ]

    def __init__(
        self,
        title: str,
        content: Any,
        is_markdown: bool = False,
        pty_session: Optional[PtySession] = None,
    ) -> None:
        super().__init__()
        self._zoom_title = title
        self._zoom_content = content
        self._is_markdown = is_markdown
        self._pty_session = pty_session

    def compose(self) -> ComposeResult:
        box = Vertical(id="zoom-dialog")
        if self._pty_session is not None:
            box.border_title = f"{self._zoom_title}  (PTY Interactivo · rueda/PgUp scroll · Ctrl+Z volver al CLI · Ctrl+G Navegación)"
        else:
            box.border_title = f"{self._zoom_title}  (Esc / z para volver)"
        with box:
            if self._pty_session is not None:
                yield AgentTerminalWidget("", id="zoom-terminal-pane")
            else:
                with VerticalScroll(id="zoom-scroll"):
                    if self._is_markdown:
                        yield Markdown(str(self._zoom_content))
                    else:
                        yield Static(self._zoom_content)

    def on_mount(self) -> None:
        if self._pty_session is not None:
            try:
                term = self.query_one("#zoom-terminal-pane", AgentTerminalWidget)
                term.attach_pty(self._pty_session)
                term.focus()
                self.call_after_refresh(lambda: term.refresh_viewport(force=True))
            except NoMatches:
                pass


class NewSessionScreen(ModalScreen[Optional[Tuple[str, str, str, str]]]):
    """Compact modal to create a named agent session (Claude Code, Antigravity, or DeepSeek API)."""

    BINDINGS = [
        Binding("escape", "cancel", "Cancelar"),
    ]

    def __init__(self, default_tool: str = "claude-code", default_name: str = "") -> None:
        super().__init__()
        self._tool = default_tool if default_tool in ("claude-code", "antigravity", "deepseek") else "claude-code"
        self._ds_model = "deepseek-flash"
        self._default_name = default_name

    def compose(self) -> ComposeResult:
        box = Vertical(id="new-session-dialog")
        box.border_title = "Nueva Sesión de Agente"
        with box:
            yield Static("Herramienta:", classes="modal-label")
            with Horizontal(id="new-session-tools"):
                yield Button(
                    "CC · Claude Code",
                    id="btn-new-tool-cc",
                    classes="view-pill -active" if self._tool == "claude-code" else "view-pill",
                )
                yield Button(
                    "AG · Antigravity",
                    id="btn-new-tool-ag",
                    classes="view-pill -active" if self._tool == "antigravity" else "view-pill",
                )
                yield Button(
                    "DS · DeepSeek API",
                    id="btn-new-tool-ds",
                    classes="view-pill -active" if self._tool == "deepseek" else "view-pill",
                )
            yield Static("Nombre de la sesión:", classes="modal-label")
            yield Input(
                value=self._default_name,
                placeholder="ej. refactor-auth (Enter para crear)",
                id="new-session-name-input",
            )
            with Vertical(id="new-session-deepseek-fields"):
                yield Static("Modelo DeepSeek:", classes="modal-label")
                yield Select(
                    [
                        ("deepseek-flash · V4.1-Flash (default · rápido, vision)", "deepseek-flash"),
                        ("deepseek-v4-pro · V4-Pro (razonamiento avanzado)", "deepseek-v4-pro"),
                    ],
                    value=self._ds_model,
                    allow_blank=False,
                    id="new-session-ds-model-select",
                )
                yield Static("DeepSeek API Key (solo en memoria, nunca se guarda en disco):", classes="modal-label")
                yield Input(
                    value="",
                    placeholder="sk-... (vacío = usa DEEPSEEK_API_KEY del entorno)",
                    password=True,
                    id="new-session-apikey-input",
                )
            with Horizontal(id="new-session-actions"):
                yield Button("Crear", id="btn-new-session-ok")
                yield Button("Cancelar", id="btn-new-session-cancel")

    def on_mount(self) -> None:
        self._sync_deepseek_fields()
        try:
            self.query_one("#new-session-name-input", Input).focus()
        except NoMatches:
            pass

    def action_cancel(self) -> None:
        self.dismiss(None)

    def _sync_deepseek_fields(self) -> None:
        try:
            self.query_one("#new-session-deepseek-fields").display = self._tool == "deepseek"
        except NoMatches:
            pass

    def _select_tool(self, tool: str) -> None:
        self._tool = tool
        try:
            self.query_one("#btn-new-tool-cc", Button).set_class(tool == "claude-code", "-active")
            self.query_one("#btn-new-tool-ag", Button).set_class(tool == "antigravity", "-active")
            self.query_one("#btn-new-tool-ds", Button).set_class(tool == "deepseek", "-active")
        except NoMatches:
            pass
        self._sync_deepseek_fields()
        if tool == "deepseek":
            try:
                self.query_one("#new-session-apikey-input", Input).focus()
            except NoMatches:
                pass

    @on(Select.Changed, "#new-session-ds-model-select")
    def handle_ds_model_changed(self, event: Select.Changed) -> None:
        if isinstance(event.value, str) and event.value in ("deepseek-flash", "deepseek-v4-pro"):
            self._ds_model = event.value

    def _submit(self) -> None:
        try:
            name = self.query_one("#new-session-name-input", Input).value.strip()
        except NoMatches:
            name = self._default_name
        api_key = ""
        model = self._ds_model
        if self._tool == "deepseek":
            try:
                api_key = self.query_one("#new-session-apikey-input", Input).value.strip()
            except NoMatches:
                api_key = ""
            try:
                sel_val = self.query_one("#new-session-ds-model-select", Select).value
                if isinstance(sel_val, str) and sel_val in ("deepseek-flash", "deepseek-v4-pro"):
                    model = sel_val
            except NoMatches:
                pass
        self.dismiss((self._tool, name, api_key, model))

    @on(Input.Submitted, "#new-session-name-input")
    def handle_submit_input(self, _event: Input.Submitted) -> None:
        self._submit()

    @on(Input.Submitted, "#new-session-apikey-input")
    def handle_submit_apikey(self, _event: Input.Submitted) -> None:
        self._submit()

    @on(Button.Pressed)
    def handle_buttons(self, event: Button.Pressed) -> None:
        bid = event.button.id
        if bid == "btn-new-tool-cc":
            self._select_tool("claude-code")
        elif bid == "btn-new-tool-ag":
            self._select_tool("antigravity")
        elif bid == "btn-new-tool-ds":
            self._select_tool("deepseek")
        elif bid == "btn-new-session-ok":
            self._submit()
        elif bid == "btn-new-session-cancel":
            self.dismiss(None)


class CliInstallScreen(ModalScreen[Optional[str]]):
    """Modal shown when the session's agent CLI (`claude` / `agy`) is not installed in PATH."""

    BINDINGS = [
        Binding("escape", "cancel", "Cancelar"),
    ]

    def __init__(self, cli_info: Dict[str, Any]) -> None:
        super().__init__()
        self._info = cli_info

    def compose(self) -> ComposeResult:
        info = self._info
        box = Vertical(id="cli-install-dialog")
        box.border_title = f"CLI no instalado · {info['display_name']}"
        with box:
            msg = Text()
            msg.append("▲ No se encontró el comando ", style="bold #fbbf24")
            msg.append(f"`{info['binary']}`", style="bold #f8fafc")
            msg.append(" en tu PATH.\n\n", style="bold #fbbf24")
            msg.append("Comando de instalación:\n", style="bold #94a3b8")
            msg.append(f"  {info['install_display']}\n\n", style="bold #8aa8cc")
            msg.append("Importante (login requerido):\n", style="bold #d9b15f")
            msg.append(f"  {info['login_hint']}\n", style="#cbd5e1")
            msg.append(f"  Docs: {info['docs_url']}", style="#64748b")
            yield Static(msg, id="cli-install-body")
            with Horizontal(id="cli-install-actions"):
                yield Button("Instalar ahora", id="btn-cli-install")
                yield Button("Abrir Shell", id="btn-cli-shell")
                yield Button("Cancelar", id="btn-cli-cancel")

    def on_mount(self) -> None:
        try:
            self.query_one("#btn-cli-install", Button).focus()
        except NoMatches:
            pass

    def action_cancel(self) -> None:
        self.dismiss(None)

    @on(Button.Pressed)
    def handle_buttons(self, event: Button.Pressed) -> None:
        bid = event.button.id
        if bid == "btn-cli-install":
            self.dismiss("install")
        elif bid == "btn-cli-shell":
            self.dismiss("shell")
        elif bid == "btn-cli-cancel":
            self.dismiss(None)


class AosTuiApp(App):
    """Real-time monitoring and control center for DASS-AOS."""

    CSS_PATH = Path(__file__).with_name("styles.tcss")
    TITLE = "DASS-AOS Monitor"

    BINDINGS = [
        Binding("1", "switch_tab('tab-overview')", "Resumen", show=True),
        Binding("2", "switch_tab('tab-plans')", "Docs", show=True),
        Binding("3", "switch_tab('tab-agents')", "Agentes", show=True),
        Binding("4", "switch_tab('tab-git')", "Git", show=True),
        Binding("5", "switch_tab('tab-console')", "Consola", show=True),
        Binding("6", "switch_tab('tab-tokens')", "Tokens", show=True),
        Binding("space", "toggle_pause", "Pausar", show=True),
        Binding("z", "toggle_zoom", "Zoom", show=True),
        Binding("ctrl+z", "toggle_zoom", "Zoom", show=False),
        Binding("alt+z", "toggle_zoom", "Zoom", show=False),
        Binding("f10", "toggle_zoom", "Zoom", show=False),
        Binding("g", "toggle_subagent_graph", "Grafo", show=True),
        Binding("m", "toggle_mute", "Mute", show=True),
        Binding("n", "new_agent_session", "Nueva", show=False),
        Binding("k", "stop_agent_session", "Stop", show=False),
        Binding("escape", "stop_voice", "Cortar Voz", show=False),
        Binding("r", "refresh_now", "Refrescar", show=True),
        Binding("v", "run_verify", "Verify", show=True),
        Binding("s", "run_scan", "Scan", show=True),
        Binding("u", "run_update", "Update", show=True),
        Binding("y", "run_sync", "Sync", show=False),
        Binding("f", "run_refresh_cmd", "Refresh", show=False),
        Binding("t", "cycle_theme", "Tema", show=False),
        Binding("c", "toggle_compact", "Compacto", show=True),
        Binding("p", "toggle_pulse", "Pulso", show=False),
        Binding("right_square_bracket", "toggle_agents_right", "Tasks", show=False),
        Binding("question_mark", "show_help", "Controles", show=True),
        Binding("f1", "show_help", "Controles", show=False),
        Binding("q", "quit", "Salir", show=True),
    ]

    def __init__(
        self,
        project_root: Path,
        interval: float = 1.5,
        claude_home: Optional[Path] = None,
        antigravity_home: Optional[Path] = None,
        compact: bool = False,
    ) -> None:
        super().__init__()
        self.project_root = project_root.resolve()
        self.interval = max(0.5, float(interval))
        self.claude_home = claude_home
        self.antigravity_home = antigravity_home
        cfg_compact = False
        try:
            from ..sync import read_config

            cfg_compact = bool(read_config(self.project_root).get("tui_compact", False))
        except Exception:
            cfg_compact = False
        self._compact = bool(compact or cfg_compact)
        self._compact_manual = bool(compact or cfg_compact)
        self._pulse_visible = False
        self._agents_right_visible = True
        self._agents_right_manual = False

        self.snapshot: Optional[TelemetrySnapshot] = None
        self.events: List[LiveEvent] = []
        self._pulse_history: List[int] = []
        self._refreshing = False
        self._runner_busy = False
        self._paused = False
        self._theme_idx = 0
        self._last_slow_check_ts = 0.0
        self._last_git_check_ts = 0.0
        self._tokens_warmed = False

        self._doc_paths: Dict[str, Path] = {}
        self._selected_doc_key: Optional[str] = None
        self._last_doc_sig: Optional[Tuple[str, int]] = None

        self._sessions_by_key: Dict[str, AgentSessionInfo] = {}
        self._selected_session_key: Optional[str] = None
        self._last_session_sig: Optional[tuple] = None

        self._tasks_by_key: Dict[str, AgentTaskInfo] = {}
        self._all_tasks: List[AgentTaskInfo] = []
        self._tasks_filter_mode: str = "session"
        self._selected_task_key: Optional[str] = None
        self._last_task_tail_sig: Optional[tuple] = None
        self._last_action_btn_sig: Optional[tuple] = None

        self._selected_git_path: Optional[str] = None
        self._git_changes_by_path: Dict[str, GitFileChange] = {}
        self._last_diff_sig: Optional[tuple] = None

        self._table_sigs: Dict[str, List[Tuple[Optional[str], Tuple[str, ...]]]] = {}
        self._runner_jobs: List[AgentTaskInfo] = []
        self._active_proc: Optional[subprocess.Popen] = None
        self._dirty_tabs: Set[str] = set()
        self._agent_right_mode: str = "terminal"
        self._tokens_breakdown_mode: str = "cat"
        self.alerts = AlertDispatcher(muted=False)
        cli_home_override = (
            (antigravity_home.parent / "antigravity-cli")
            if antigravity_home is not None
            else None
        )
        self.controller = SessionController(
            project_root=self.project_root,
            antigravity_cli_home=cli_home_override,
        )

    def compose(self) -> ComposeResult:
        with Horizontal(id="top-bar"):
            yield Static(f"{self.project_root.name} · v{VERSION}", id="top-project")
            yield Static(brand_lockup_compact(VERSION), id="brand-logo")

        with TabbedContent(initial="tab-overview", id="main-tabs"):
            # 1. Dashboard / Resumen
            with TabPane("1 · Resumen", id="tab-overview"):
                with Horizontal(classes="kpi-row"):
                    yield Static("", id="kpi-plan", classes="kpi-card")
                    yield Static("", id="kpi-agents", classes="kpi-card")
                    yield Static("", id="kpi-git", classes="kpi-card")
                    yield Static("", id="kpi-health", classes="kpi-card kpi-card-last")
                with Horizontal(classes="dash-split"):
                    with Vertical(id="dash-left"):
                        with Vertical(id="dash-phases-box", classes="panel"):
                            yield DataTable(id="dash-phases-table")
                        with Vertical(id="dash-agents-box", classes="panel"):
                            yield DataTable(id="dash-agents-table")
                    with Vertical(id="dash-right"):
                        with Vertical(id="dash-feed-box", classes="panel"):
                            yield RichLog(id="live-feed-log", wrap=True, highlight=False, markup=False)
                        with Vertical(id="dash-pulse-box", classes="panel"):
                            yield Static("", id="dash-pulse-content")

            # 2. Docs & Memoria (Planes, Specs, ADRs, Gotchas, Lecciones)
            with TabPane("2 · Docs & Memoria", id="tab-plans"):
                with Horizontal(classes="split-h"):
                    with Vertical(classes="col-left-narrow panel", id="plans-list-box"):
                        yield DataTable(id="plans-table")
                    with Vertical(classes="col-right-wide"):
                        with VerticalScroll(id="plans-doc-scroll"):
                            yield Markdown("", id="plans-markdown")

            # 3. Agentes & Tasks (3-column amux layout: Left=Sessions/Graph/Timeline, Center=Terminal, Right=Tasks/Log)
            with TabPane("3 · Agentes & Tasks", id="tab-agents"):
                with Horizontal(classes="split-h", id="agents-amux-grid"):
                    # Left column: Sessions (top) + Subagent Graph (middle) + Timeline (bottom)
                    with Vertical(id="agents-col-left"):
                        with Vertical(id="agents-sessions-box", classes="panel"):
                            yield DataTable(id="agents-sessions-table")
                            with Horizontal(id="sessions-action-bar"):
                                yield Button("+ Nueva", id="btn-agent-new", classes="view-action-pill")
                        with Vertical(id="agents-graph-box", classes="panel"):
                            yield RichLog(id="agents-graph-log", wrap=False, markup=False, auto_scroll=False)
                        with Vertical(id="agents-timeline-box", classes="panel"):
                            yield RichLog(id="agents-activity-log", wrap=True, markup=False)

                    # Center column: Main PTY Terminal / Blueprint Canvas + prompt composer
                    with Vertical(id="agents-col-center"):
                        with Vertical(id="agents-right-box", classes="panel"):
                            with Horizontal(id="agent-view-bar"):
                                yield Button("Terminal", id="btn-view-terminal", classes="view-pill -active")
                                yield Button("Grafo (g)", id="btn-view-graph", classes="view-pill")
                                yield Button("Timeline", id="btn-view-inspector", classes="view-pill")
                                yield Button("Detalle", id="btn-view-log", classes="view-pill")
                                yield Static("", id="agent-view-spacer")
                            with Vertical(id="agents-activity-box"):
                                yield Static("", id="agents-session-summary")
                                yield AgentTerminalWidget("", id="agent-terminal-pane")
                                yield RichLog(id="agent-center-canvas", wrap=False, markup=False, auto_scroll=False)
                        with Horizontal(id="agent-composer-row"):
                            yield Input(
                                placeholder="Enviar prompt a la sesión (Enter · /voice)...",
                                id="agent-prompt-input",
                            )
                            yield Button("CLI", id="btn-agent-attach")
                            yield Button("Voz", id="btn-agent-voice")
                            yield Button("Stop", id="btn-agent-stop")

                    # Right column: Selected Session Tasks (top) + Selected Task Log (bottom)
                    with Vertical(id="agents-col-right"):
                        with Vertical(id="agents-tasks-box", classes="panel"):
                            with Horizontal(id="tasks-filter-bar"):
                                yield Button("Sesión (0)", id="btn-tasks-filter-session", classes="filter-pill -active")
                                yield Button("Todas (0)", id="btn-tasks-filter-all", classes="filter-pill")
                            yield DataTable(id="agents-tasks-table")
                        with Vertical(id="agents-log-box", classes="panel"):
                            yield RichLog(id="agents-task-log", wrap=True, markup=False, auto_scroll=False)

            # 4. Git & Diff
            with TabPane("4 · Git & Diff", id="tab-git"):
                with Horizontal(classes="split-h"):
                    with Vertical(classes="col-left-mid"):
                        with Vertical(id="git-files-box", classes="panel"):
                            yield DataTable(id="git-files-table")
                        with Vertical(id="git-commits-box", classes="panel"):
                            yield RichLog(id="git-commits-log", wrap=False, markup=False, auto_scroll=False)
                    with Vertical(id="git-diff-box", classes="col-right-wide panel"):
                        yield RichLog(id="git-diff-log", wrap=False, markup=False, auto_scroll=False)

            # 5. Consola / Acciones
            with TabPane("5 · Consola", id="tab-console"):
                with Horizontal(id="runner-toolbar"):
                    yield Button("Verify (v)", id="btn-verify")
                    yield Button("Scan (s)", id="btn-scan")
                    yield Button("Update (u)", id="btn-update")
                    yield Button("Doctor", id="btn-doctor")
                    yield Static("[bold #9aa59c]● Listo[/]", id="runner-status-bar")
                with Vertical(id="runner-output-box", classes="panel"):
                    yield RichLog(id="runner-log", wrap=True, markup=False)

            # 6. Tokens & Desglose de Gasto (2x2 layout with breakdown pill switcher)
            with TabPane("6 · Tokens", id="tab-tokens"):
                with Horizontal(classes="kpi-row"):
                    yield Static("", id="kpi-tok-in", classes="kpi-card")
                    yield Static("", id="kpi-tok-cache", classes="kpi-card")
                    yield Static("", id="kpi-tok-out", classes="kpi-card")
                    yield Static("", id="kpi-tok-ctx", classes="kpi-card kpi-card-last")
                with Horizontal(id="tokens-grid"):
                    with Vertical(id="tokens-left"):
                        with Vertical(id="tokens-breakdown-box", classes="panel"):
                            with Horizontal(id="tokens-breakdown-bar"):
                                yield Button("Categoría", id="btn-tok-cat", classes="filter-pill -active")
                                yield Button("Modelo", id="btn-tok-models", classes="filter-pill")
                                yield Button("Módulo", id="btn-tok-modules", classes="filter-pill")
                            yield DataTable(id="tokens-cat-table")
                            yield DataTable(id="tokens-models-table")
                            yield DataTable(id="tokens-modules-table")
                        with Vertical(id="tokens-tools-box", classes="panel"):
                            yield DataTable(id="tokens-tools-table")
                    with Vertical(id="tokens-right"):
                        with Vertical(id="tokens-sessions-box", classes="panel"):
                            yield DataTable(id="tokens-sessions-table")
                        with Vertical(id="tokens-harness-box", classes="panel"):
                            yield DataTable(id="tokens-harness-table")

    def on_mount(self) -> None:
        self._init_panel_titles()
        self._init_tables()
        self._init_console_welcome()
        self._apply_agent_right_mode()
        self._apply_tokens_breakdown_mode()
        self._apply_compact_mode()
        self._apply_pulse_visibility()
        self._apply_agents_right_visibility()
        # Fast first paint (<100ms): defer heavy doctor/native checks by 150ms.
        self._refresh_worker(force_slow=False)
        self.set_timer(0.15, lambda: self._refresh_worker(force_slow=True))
        self.set_interval(self.interval, self._tick_refresh)
        self.set_interval(0.15, self._tick_pty)

    def _apply_compact_mode(self) -> None:
        try:
            self.screen.set_class(self._compact, "-compact")
        except Exception:
            pass

    def _apply_pulse_visibility(self) -> None:
        try:
            self._main_query("#dash-pulse-box").display = self._pulse_visible
        except NoMatches:
            pass

    def _apply_agents_right_visibility(self) -> None:
        try:
            self._main_query("#agents-col-right").display = self._agents_right_visible
        except NoMatches:
            pass

    def action_toggle_compact(self) -> None:
        self._compact = not self._compact
        self._compact_manual = True
        self._apply_compact_mode()

    def action_toggle_pulse(self) -> None:
        self._pulse_visible = not self._pulse_visible
        self._apply_pulse_visibility()

    def action_toggle_agents_right(self) -> None:
        self._agents_right_visible = not self._agents_right_visible
        self._agents_right_manual = True
        self._apply_agents_right_visibility()

    def on_resize(self, event: Any) -> None:
        size = getattr(event, "size", None)
        if size is None:
            return
        if not self._compact_manual:
            auto_compact = size.height < 30
            if auto_compact != self._compact:
                self._compact = auto_compact
                self._apply_compact_mode()
        if not self._agents_right_manual:
            want_right = size.width >= 110
            if want_right != self._agents_right_visible:
                self._agents_right_visible = want_right
                self._apply_agents_right_visibility()

    def _init_console_welcome(self) -> None:
        try:
            self._main_query("#runner-output-box").border_subtitle = "[dim]z Zoom[/]"
            rlog = self._main_query("#runner-log", RichLog)
            intro = Text()
            for bar_c in ("#b89146", "#537195", "#844747", "#5b635d"):
                intro.append("▪", style=bar_c)
            intro.append("  Comandos disponibles en DASS-AOS\n", style="bold #d9b15f")
            intro.append("─" * 64 + "\n\n", style="#1f2b3b")
            cmds = (
                ("Verify (v)", "aos verify", "#9aa59c", "Ejecuta linters y suite de tests configurados en .aos/config.json."),
                ("Scan (s)", "aos scan --dry-run", "#c46a6a", "Análisis estático de seguridad (Semgrep / Checkov)."),
                ("Update (u)", "aos update", "#d9b15f", "Migra .aos/, sincroniza instrucciones y actualiza adapt-native."),
                ("Doctor", "aos doctor", "#8aa8cc", "Audita salud del harness, reglas, hooks y dependencias."),
            )
            for label, cmd, color, desc in cmds:
                intro.append(f"  {label:<12} ", style=f"bold {color}")
                intro.append(f"{cmd:<20} ", style="bold #f8fafc")
                intro.append(f"{desc}\n", style="#94a3b8")
            intro.append("\nPulsa un botón arriba o su atajo de teclado para ver la salida en tiempo real.", style="#64748b")
            rlog.write(intro)
        except NoMatches:
            pass

    def on_unmount(self) -> None:
        self.controller.stop_active_process()
        self.controller.tts.stop()
        proc = self._active_proc
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
            except OSError:
                pass

    def _init_panel_titles(self) -> None:
        titles = {
            "#top-bar": "Agent Operating System",
            "#kpi-plan": "Estado & Plan",
            "#kpi-agents": "Agentes & Tasks",
            "#kpi-git": "Git Workspace",
            "#kpi-health": "Salud Harness",
            "#dash-phases-box": "Plan Activo",
            "#dash-agents-box": "Sesiones & Tasks Activas",
            "#dash-pulse-box": "Pulso & Distribución",
            "#dash-feed-box": "Actividad en Tiempo Real",
            "#plans-list-box": "Documentos (.aos/)",
            "#plans-doc-scroll": "Vista de Documento",
            "#agents-sessions-box": "Sesiones",
            "#agents-graph-box": "Grafo de Subagentes",
            "#agents-timeline-box": "Timeline",
            "#agents-tasks-box": "Tasks",
            "#agents-right-box": "Terminal CLI (PTY)",
            "#agents-activity-box": "Terminal CLI (PTY)",
            "#agents-log-box": "Log de Task",
            "#git-files-box": "Cambios en Workspace (Git)",
            "#git-commits-box": "Commits Recientes",
            "#git-diff-box": "Diff del Archivo Seleccionado",
            "#runner-output-box": "Salida de Ejecución en Vivo",
            "#kpi-tok-in": "Input Nuevo",
            "#kpi-tok-cache": "Cache Read",
            "#kpi-tok-out": "Output & Thinking",
            "#kpi-tok-ctx": "Contexto & Harness",
            "#tokens-breakdown-box": "Desglose · Categoría",
            "#tokens-tools-box": "Top Tools Consumidoras",
            "#tokens-sessions-box": "Consumo por Sesión",
            "#tokens-harness-box": "Peso del Harness .aos/ (est.)",
        }
        for selector, title in titles.items():
            self.query_one(selector).border_title = title
        self.query_one("#top-bar").border_subtitle = (
            "[#b89146]▪[/][#537195]▪[/][#844747]▪[/][#5b635d]▪[/] "
            "[bold #d9b15f]?[/] [dim]Controles[/] · "
            "[bold #d9b15f]^p[/] [dim]Paleta[/] · "
            "[bold #c46a6a]q[/] [dim]Salir[/]"
        )
        self.query_one("#dash-feed-box").border_subtitle = "[dim]z Zoom[/]"
        legend = "[bold #d9b15f]CC[/] Claude  [bold #8aa8cc]AG[/] Agy"
        self.query_one("#agents-sessions-box").border_subtitle = legend
        self.query_one("#tokens-sessions-box").border_subtitle = legend

    def _init_tables(self) -> None:
        specs = [
            ("#dash-phases-table", ("Estado", "Fase / Subtarea")),
            ("#dash-agents-table", ("", "Sesión / Task", "Estado", "Act.")),
            ("#plans-table", ("Tipo", "Archivo", "Info")),
            ("#agents-sessions-table", ("", "Sesión", "Act.")),
            ("#agents-tasks-table", ("Task", "Est.", "Hora")),
            ("#git-files-table", ("Flag", "Archivo")),
            ("#tokens-cat-table", ("Categoría", "Input", "Output", "Total", "%", "Uso")),
            ("#tokens-models-table", ("Modelo", "Turnos", "Input", "Output", "%", "Uso")),
            ("#tokens-tools-table", ("Tool", "Calls", "Input", "Output", "%", "Uso")),
            ("#tokens-sessions-table", ("", "Sesión", "In", "Cache", "Out", "Ctx", "$")),
            ("#tokens-modules-table", ("Módulo / Ruta", "Touch", "Input", "Output", "%", "Uso")),
            ("#tokens-harness-table", ("Área", "Clase", "Arch.", "~Tokens")),
        ]
        for selector, cols in specs:
            table = self.query_one(selector, DataTable)
            table.cursor_type = "row"
            table.zebra_stripes = True
            # Cell colors (bars, severities, numbers) win over cursor/hover; those only tint the row.
            table.cursor_foreground_priority = "renderable"
            table.add_columns(*cols)

    def _main_query(self, selector: str, expect_type: Any = None) -> Any:
        """Query the base dashboard screen even when a modal overlay is stacked."""
        root = self.screen_stack[0] if self.screen_stack else self.screen
        if expect_type is not None:
            return root.query_one(selector, expect_type)
        return root.query_one(selector)

    def _sync_table(
        self,
        selector: str,
        rows: List[Tuple[Optional[str], Sequence[Any]]],
        preserve_key: Optional[str] = None,
    ) -> None:
        """Update a DataTable only when its content changes, preserving cursor row."""
        sig = [(key, tuple(_cell_sig(c) for c in cells)) for key, cells in rows]
        if self._table_sigs.get(selector) == sig:
            return
        self._table_sigs[selector] = sig

        table = self._main_query(selector, DataTable)
        target_row_idx: Optional[int] = None
        if preserve_key is not None:
            for idx, (key, _) in enumerate(rows):
                if key == preserve_key:
                    target_row_idx = idx
                    break
        elif table.row_count > 0:
            target_row_idx = min(table.cursor_row, max(len(rows) - 1, 0))

        table.clear()
        for key, cells in rows:
            if key is not None:
                table.add_row(*cells, key=key)
            else:
                table.add_row(*cells)

        if target_row_idx is not None and rows:
            table.move_cursor(row=target_row_idx, animate=False)

    def _tick_refresh(self) -> None:
        if self._paused:
            return
        if not self._refreshing:
            self._refresh_worker(force_slow=False)

    def _tick_pty(self) -> None:
        if not self.is_mounted or not self.screen_stack:
            return
        self.controller.tts.poll()
        self._update_agent_action_buttons()
        if not self.controller.pty_sessions:
            return
        changed = self.controller.poll_all_ptys(self._sessions_by_key)
        closed_ptys = list(self.controller.recently_closed_ptys)
        self.controller.recently_closed_ptys.clear()
        closed_keys = {k for k, _ in closed_ptys}
        if closed_keys:
            if isinstance(self.screen, ZoomScreen):
                z_pty = self.screen._pty_session
                if z_pty is not None and z_pty.session_key in closed_keys:
                    self.screen.dismiss(None)
            try:
                term = self._main_query("#agent-terminal-pane", AgentTerminalWidget)
                if term.pty_session is not None and term.pty_session.session_key in closed_keys:
                    term.attach_pty(None)
                    if self.focused is term:
                        try:
                            self._main_query("#agents-sessions-table", DataTable).focus()
                        except NoMatches:
                            self.set_focus(None)
            except NoMatches:
                pass
            for ckey, _code in closed_ptys:
                csess = self._sessions_by_key.get(ckey)
                label = csess.title if csess is not None else ckey
                self.notify(f"Terminal cerrada (/exit): {label}", timeout=2.5)
            self._last_session_sig = None
            try:
                self._render_selected_session()
                self._update_agent_action_buttons()
            except NoMatches:
                pass
        newly_pending = self.alerts.process_sessions(list(self._sessions_by_key.values()))
        for psess in newly_pending:
            reason = psess.pending_reason or "Esperando acción en terminal"
            self.notify(f"! PENDING ({psess.title}): {reason}", severity="warning", timeout=5.0)
        if changed:
            if isinstance(self.screen, ZoomScreen):
                try:
                    self.screen.query_one("#zoom-terminal-pane", AgentTerminalWidget).refresh_viewport()
                except NoMatches:
                    pass
            else:
                try:
                    term = self._main_query("#agent-terminal-pane", AgentTerminalWidget)
                    term.refresh_viewport()
                    self._render_selected_session()
                except NoMatches:
                    pass

    def _apply_agent_right_mode(self) -> None:
        try:
            term = self._main_query("#agent-terminal-pane", AgentTerminalWidget)
            canvas = self._main_query("#agent-center-canvas", RichLog)
            right_box = self._main_query("#agents-right-box")
            box = self._main_query("#agents-activity-box")
            graph_box = self._main_query("#agents-graph-box")
            timeline_box = self._main_query("#agents-timeline-box")
            log_box = self._main_query("#agents-log-box")
            mode = self._agent_right_mode
            is_term = mode == "terminal"
            is_graph = mode == "graph"
            is_log = mode == "log"
            # Outer 3-column amux panels stay visible simultaneously; center switches between live PTY and rich Canvas!
            box.display = True
            log_box.display = True
            graph_box.display = True
            timeline_box.display = True
            term.display = is_term
            canvas.display = not is_term
            graph_box.set_class(is_graph, "-focused-pane")
            timeline_box.set_class(mode == "inspector", "-focused-pane")
            log_box.set_class(is_log, "-focused-pane")
            if is_term:
                title = "Terminal CLI (PTY)"
                subtitle = "Enter conectar · g Workflows · Ctrl+Z Zoom · Ctrl+G salir"
            elif is_graph:
                title = "Grafo de Subagentes & Workflows"
                subtitle = "g volver a Terminal · z Zoom pantalla completa"
            elif is_log:
                title = log_box.border_title or "Detalle de Workflow / Task"
                subtitle = "z Zoom · g Grafo"
            else:
                title = "Timeline & Detalle"
                subtitle = "z Zoom · g Grafo"
            box.border_title = title
            box.border_subtitle = subtitle
            right_box.border_title = title
            right_box.border_subtitle = subtitle
            graph_box.border_subtitle = "g expandir · z Zoom"
            timeline_box.border_subtitle = "z Zoom"
            pill_map = {
                "#btn-view-terminal": "terminal",
                "#btn-view-inspector": "inspector",
                "#btn-view-graph": "graph",
                "#btn-view-log": "log",
            }
            for sel, target in pill_map.items():
                try:
                    self._main_query(sel, Button).set_class(mode == target, "-active")
                except NoMatches:
                    pass
            self._last_session_sig = None
            self._render_selected_session()
            self._last_task_tail_sig = None
            self._render_selected_task()
            self._update_agent_action_buttons()
            if is_term:
                term.refresh_viewport()
            else:
                self.call_after_refresh(self._refresh_center_canvas_after_layout)
        except NoMatches:
            pass

    def _refresh_center_canvas_after_layout(self) -> None:
        if not self.is_mounted or not self.screen_stack or self._agent_right_mode == "terminal":
            return
        self._last_session_sig = None
        self._last_task_tail_sig = None
        try:
            self._render_selected_session()
            self._render_selected_task()
        except NoMatches:
            pass

    def _set_agent_right_mode(self, mode: str) -> None:
        if mode not in ("terminal", "inspector", "graph", "log"):
            return
        self._agent_right_mode = mode
        self._apply_agent_right_mode()

    def _set_tasks_filter(self, mode: str) -> None:
        if mode not in ("session", "all"):
            return
        self._tasks_filter_mode = mode
        try:
            self._main_query("#btn-tasks-filter-session", Button).set_class(mode == "session", "-active")
            self._main_query("#btn-tasks-filter-all", Button).set_class(mode == "all", "-active")
        except NoMatches:
            pass
        self._sync_tasks_table()

    def voice_hold_latch_allowed(self) -> bool:
        """Only latch hold-to-talk when `/voice` is on for the selected session."""
        skey = self._selected_session_key or ""
        sess = self._sessions_by_key.get(skey)
        return bool(skey) and self.controller.is_voice_enabled(
            skey, telemetry_voice_active=bool(sess is not None and sess.voice_active)
        )

    def _update_agent_action_buttons(self) -> None:
        skey = self._selected_session_key or ""
        sess = self._sessions_by_key.get(skey)
        live_pty = self.controller.pty_sessions.get(skey)
        pty_live = live_pty is not None and live_pty.alive
        voice_on = bool(
            skey
            and self.controller.is_voice_enabled(
                skey,
                telemetry_voice_active=bool(sess is not None and sess.voice_active),
            )
        )
        speaking = self.controller.tts.is_speaking
        queued = self.controller.tts.queue_size
        sig = (skey, pty_live, voice_on, speaking, queued)
        if sig == self._last_action_btn_sig:
            return
        self._last_action_btn_sig = sig
        try:
            btn_cli = self._main_query("#btn-agent-attach", Button)
            btn_cli.label = "CLI ●" if pty_live else "CLI"
            btn_cli.set_class(pty_live, "-pty-live")
        except NoMatches:
            pass
        try:
            btn_voice = self._main_query("#btn-agent-voice", Button)
            if speaking:
                btn_voice.label = f"» Hablando (+{queued})" if queued > 0 else "» Hablando…"
            elif voice_on:
                btn_voice.label = "Voz ON"
            else:
                btn_voice.label = "Voz"
            btn_voice.set_class(voice_on and not speaking, "-voice-on")
            btn_voice.set_class(speaking, "-voice-speaking")
        except NoMatches:
            pass

    def action_toggle_agent_view(self) -> None:
        cycle = {"terminal": "graph", "graph": "inspector", "inspector": "terminal", "log": "terminal"}
        self._agent_right_mode = cycle.get(self._agent_right_mode, "terminal")
        self._apply_agent_right_mode()

    def action_toggle_subagent_graph(self) -> None:
        self.action_switch_tab("tab-agents")
        self._agent_right_mode = "terminal" if self._agent_right_mode == "graph" else "graph"
        self._apply_agent_right_mode()

    def _attach_pty_now(
        self,
        sess: AgentSessionInfo,
        command_override: Optional[Sequence[str]] = None,
        banner: Optional[str] = None,
    ) -> Optional[PtySession]:
        self._agent_right_mode = "terminal"
        self._apply_agent_right_mode()
        try:
            term = self._main_query("#agent-terminal-pane", AgentTerminalWidget)
            cols = max(40, term.size.width - 2) if term.size.width > 20 else 90
            rows = max(10, term.size.height - 2) if term.size.height > 6 else 24
            prev_pty = term.pty_session
            pty_sess = self.controller.open_or_attach_pty(
                sess,
                cols=cols,
                rows=rows,
                command_override=command_override,
            )
            if banner and prev_pty is not pty_sess:
                pty_sess.screen.feed(banner)
            term.attach_pty(pty_sess)
            term.focus()
            self._update_agent_action_buttons()
            if prev_pty is not pty_sess:
                self.notify(f"CLI conectado en PTY: {sess.title} (Ctrl+G para salir de Modo Terminal)", timeout=2.5)
            return pty_sess
        except NoMatches:
            return None

    def action_attach_agent_pty(self) -> None:
        self.action_switch_tab("tab-agents")
        sess = self._sessions_by_key.get(self._selected_session_key or "")
        if sess is None:
            sess = self.controller.create_named_session("herdr-1")
            skey = f"{sess.tool}:{sess.session_id}"
            self._sessions_by_key[skey] = sess
            self._selected_session_key = skey
        else:
            skey = f"{sess.tool}:{sess.session_id}"

        existing = self.controller.pty_sessions.get(skey)
        if existing is not None and existing.alive:
            self._attach_pty_now(sess)
            return

        if sess.tool == "deepseek":
            self._set_agent_right_mode("inspector")
            try:
                self._main_query("#agent-prompt-input", Input).focus()
            except NoMatches:
                pass
            self.notify("Sesión DeepSeek API lista — escribe tu prompt abajo", timeout=2.0)
            return

        cli_info = self.controller.check_cli_availability(sess.tool)
        if not cli_info["installed"]:
            def _on_choice(choice: Optional[str]) -> None:
                if choice == "install":
                    banner = (
                        f"\x1b[1;38;2;217;177;95m◆ Instalando {cli_info['display_name']}...\x1b[0m\r\n"
                        f"\x1b[38;2;138;168;204m$ {cli_info['install_display']}\x1b[0m\r\n"
                        f"\x1b[38;2;148;163;184mNota: {cli_info['login_hint']}\x1b[0m\r\n\r\n"
                    )
                    self._attach_pty_now(sess, command_override=cli_info["install_argv"], banner=banner)
                elif choice == "shell":
                    banner = (
                        f"\x1b[1;38;2;217;177;95m◆ {cli_info['display_name']} no instalado (`{cli_info['binary']}`).\x1b[0m\r\n"
                        f"\x1b[38;2;138;168;204m  Instalar: {cli_info['install_display']}\x1b[0m\r\n"
                        f"\x1b[38;2;148;163;184m  {cli_info['login_hint']}\x1b[0m\r\n\r\n"
                    )
                    self._attach_pty_now(sess, command_override=cli_info["shell_argv"], banner=banner)

            self.push_screen(CliInstallScreen(cli_info), callback=_on_choice)
            return

        self._attach_pty_now(sess)

    def action_toggle_pause(self) -> None:
        self._paused = not self._paused
        if self.snapshot is not None:
            self._update_header(self.snapshot)
        state = "pausado (Espacio para reanudar)" if self._paused else "reanudado en vivo"
        self.notify(f"Monitor {state}", timeout=2.0)

    def action_show_help(self) -> None:
        def _on_menu_choice(action_name: Optional[str]) -> None:
            if not action_name:
                return
            if action_name == "run_doctor":
                self._start_aos_command("doctor", ["doctor"])
                return
            if action_name == "quit":
                self.exit()
                return
            handler = getattr(self, f"action_{action_name}", None)
            if callable(handler):
                handler()

        self.push_screen(HelpScreen(), callback=_on_menu_choice)

    def action_cycle_theme(self) -> None:
        old_cls = _THEMES[self._theme_idx]
        self._theme_idx = (self._theme_idx + 1) % len(_THEMES)
        new_cls = _THEMES[self._theme_idx]
        self.screen.remove_class(old_cls)
        self.screen.add_class(new_cls)
        label = new_cls.replace("theme-", "").capitalize()
        self.notify(f"Tema: {label}", timeout=1.5)

    def _zoom_payload(self) -> Tuple[str, Any, bool]:
        tab = self.query_one("#main-tabs", TabbedContent).active
        focused_id = self.focused.id if self.focused else ""

        if tab == "tab-plans" and self._selected_doc_key in self._doc_paths:
            path = self._doc_paths[self._selected_doc_key]
            text = path.read_text(encoding="utf-8", errors="replace") if path.is_file() else ""
            return path.name, text, True
        if tab == "tab-git" and self._selected_git_path:
            ch = self._git_changes_by_path.get(self._selected_git_path)
            orig = ch.orig_path if ch is not None else ""
            diff_text = read_git_file_diff(self.project_root, self._selected_git_path, max_lines=1000, orig_path=orig)
            title_path = f"{orig} → {self._selected_git_path}" if orig else self._selected_git_path
            zoom_w = max(60, int(self.size.width * 0.88) - 6) if self.size.width > 0 else 110
            out = Text()
            for ln in format_diff_lines(diff_text, rel_path=self._selected_git_path, max_width=zoom_w):
                out.append_text(ln)
                out.append("\n")
            return f"Git Diff · {title_path}", out, False
        if tab == "tab-agents":
            zoom_w = max(64, int(self.size.width * 0.88) - 6) if self.size.width > 0 else 108
            if (self._agent_right_mode == "graph" or focused_id == "agents-graph-log") and focused_id not in ("agents-tasks-table", "agents-task-log"):
                sess = self._sessions_by_key.get(self._selected_session_key or "")
                out = format_subagent_graph(
                    sess,
                    list(self._sessions_by_key.values()),
                    list(self._all_tasks),
                    expanded=True,
                    width=zoom_w,
                )
                return f"Workflows & Subagentes · {sess.title if sess else '-'}", out, False
            if self._agent_right_mode == "log":
                task = self._tasks_by_key.get(self._selected_task_key or "")
                out = Text()
                if task:
                    for ln in format_task_detail_lines(task, width=zoom_w):
                        out.append_text(ln)
                        out.append("\n")
                return f"Detalle · {task.title if task else 'sin task'}", out or Text("(sin salida)"), False
            live_pty = self.controller.pty_sessions.get(self._selected_session_key or "")
            if live_pty is not None and (focused_id == "agent-terminal-pane" or self._agent_right_mode == "terminal"):
                live_pty.poll_output()
                sess = self._sessions_by_key.get(self._selected_session_key or "")
                out = format_session_detail_summary(sess)
                out.append("\n\n")
                out.append_text(live_pty.screen.render_rich(show_cursor=True))
                return f"Terminal PTY · {sess.title if sess else '-'}", out, False
            if (
                self._agent_right_mode == "inspector"
                and focused_id not in ("agents-tasks-table", "agents-task-log")
            ) or focused_id == "agents-activity-log" or (not self._selected_task_key and self._selected_session_key):
                sess = self._sessions_by_key.get(self._selected_session_key or "")
                out = format_session_detail_summary(sess)
                out.append("\n\n")
                for item in (sess.activities if sess else []):
                    out.append(f"{item.timestamp} [{item.kind}] {item.summary}\n")
                return f"Timeline · {sess.title if sess else '-'}", out, False
            task = self._tasks_by_key.get(self._selected_task_key or "")
            out = Text()
            if task:
                for ln in format_task_detail_lines(task, width=zoom_w):
                    out.append_text(ln)
                    out.append("\n")
            return f"Detalle · {task.title if task else 'sin task'}", out or Text("(sin salida)"), False
        if tab == "tab-console" and self._runner_jobs:
            job = self._runner_jobs[0]
            out = Text()
            for ln in job.tail_lines:
                out.append_text(format_output_line(ln))
                out.append("\n")
            return f"Consola · {job.title}", out, False

        if tab == "tab-tokens" and self.snapshot:
            tok = self.snapshot.tokens
            lines_md = [
                "### Resumen de Tokens",
                f"- **Input nuevo**: {tok.input_tokens:,} · **Cache read**: {tok.cache_read_tokens:,} · **Output**: {tok.output_tokens:,}",
                "\n### Qué Gasta Más (por Categoría)",
            ]
            for c in tok.by_category:
                lines_md.append(f"- **{c.name}**: {c.total_tokens:,} (`in {c.input_tokens:,}` / `out {c.output_tokens:,}`)")
            lines_md.append("\n### Top Tools")
            for c in tok.by_tool[:15]:
                lines_md.append(f"- `{c.name}` ({c.calls} calls): {c.total_tokens:,} (`in {c.input_tokens:,}` / `out {c.output_tokens:,}`)")
            return "Monitor de Tokens", "\n".join(lines_md), True

        out = Text()
        for ev in self.events:
            out.append_text(format_live_event(ev))
            out.append("\n")
        return "Actividad en Tiempo Real", out or Text("(sin eventos)"), False

    def action_toggle_zoom(self) -> None:
        tab = self.query_one("#main-tabs", TabbedContent).active
        focused_id = self.focused.id if self.focused else ""
        if tab == "tab-agents" and focused_id not in ("agents-tasks-table", "agents-task-log"):
            skey = self._selected_session_key or ""
            sess = self._sessions_by_key.get(skey)
            live_pty = self.controller.pty_sessions.get(skey)
            if (
                sess is not None
                and self._agent_right_mode == "terminal"
                and focused_id not in ("agents-activity-log", "agents-graph-log")
            ):
                if live_pty is None:
                    cli_info = self.controller.check_cli_availability(sess.tool)
                    if not cli_info["installed"]:
                        self.action_attach_agent_pty()
                        return
                    live_pty = self.controller.open_or_attach_pty(sess, cols=100, rows=28)
                    try:
                        self._main_query("#agent-terminal-pane", AgentTerminalWidget).attach_pty(live_pty)
                    except NoMatches:
                        pass
                live_pty.poll_output()
                self.push_screen(
                    ZoomScreen(
                        f"Terminal PTY · {sess.title}",
                        "",
                        is_markdown=False,
                        pty_session=live_pty,
                    ),
                    callback=self._on_zoom_closed,
                )
                return
        title, content, is_md = self._zoom_payload()
        self.push_screen(ZoomScreen(title, content, is_markdown=is_md))

    def _on_zoom_closed(self, result: Optional[str] = None) -> None:
        if result == "nav":
            # Textual restores focus to the main PTY on pop; override it after that.
            self.call_after_refresh(self.set_focus, None)
        try:
            term = self._main_query("#agent-terminal-pane", AgentTerminalWidget)
            term.refresh_viewport(force=True)
            self._last_session_sig = None
            self._render_selected_session()
        except NoMatches:
            pass

    def action_switch_tab(self, tab_id: str) -> None:
        tabs = self.query_one("#main-tabs", TabbedContent)
        if tabs.active != tab_id:
            # Clear focus inside the outgoing pane so Textual does not bounce back when hiding it.
            self.set_focus(None)
            tabs.active = tab_id
        if self.snapshot is not None:
            self._sync_tab(tab_id, self.snapshot)

    @on(TabbedContent.TabActivated, "#main-tabs")
    def handle_tab_activated(self, event: TabbedContent.TabActivated) -> None:
        pane_id = event.pane.id if event.pane else ""
        if pane_id and self.snapshot is not None:
            self._sync_tab(pane_id, self.snapshot)

    def action_toggle_mute(self) -> None:
        muted = self.alerts.toggle_mute()
        if muted:
            self.controller.tts.stop()
        if self.snapshot is not None:
            self._update_header(self.snapshot)
        msg = "Alertas y sonido silenciados (m para activar)" if muted else "Alertas y sonido activados"
        self.notify(msg, timeout=2.0)

    def action_stop_voice(self) -> None:
        if isinstance(self.focused, Input):
            self.set_focus(None)
        if self.controller.tts.stop():
            self.notify("Locución de voz detenida", timeout=1.5)

    def _create_named_session(
        self,
        name: str,
        tool: str,
        *,
        api_key: str = "",
        model: str = "deepseek-flash",
    ) -> None:
        default_prefix = "ds" if tool == "deepseek" else "herdr"
        sess = self.controller.create_named_session(
            name.strip() or f"{default_prefix}-{len(self.controller.named_sessions) + 1}",
            tool=tool,
        )
        skey = f"{sess.tool}:{sess.session_id}"
        if tool == "deepseek":
            ds_state = self.controller.configure_deepseek_session(skey, api_key=api_key, model=model)
            sess.meta = f"{ds_state['model']} (API)"
            key_hint = "API key configurada en memoria" if ds_state.get("api_key") else "usando DEEPSEEK_API_KEY"
            sess.activities.append(
                AgentActivityItem(
                    timestamp=time.strftime("%H:%M:%S"),
                    agent="deepseek",
                    kind="info",
                    summary=f"Sesión DeepSeek ({ds_state['model']}) · {key_hint}. Escribe abajo para chatear.",
                )
            )
        self._sessions_by_key[skey] = sess
        self._selected_session_key = skey
        self._last_session_sig = None
        if tool == "deepseek":
            self._set_agent_right_mode("inspector")
        if self.snapshot is not None:
            self._update_agents_tab(self.snapshot)
        self._push_event(LiveEvent(time.strftime("%H:%M:%S"), "info", sess.tool, f"Nueva sesión creada: {sess.title}"))
        self.notify(f"Sesión creada: {sess.title}", timeout=2.0)

    def action_open_new_session_modal(self) -> None:
        self.action_switch_tab("tab-agents")
        selected = self._sessions_by_key.get(self._selected_session_key or "")
        default_tool = selected.tool if selected is not None else "claude-code"
        default_name = f"herdr-{len(self.controller.named_sessions) + 1}"

        def _on_done(result: Optional[Tuple[str, ...]]) -> None:
            if result is not None:
                tool_choice = result[0]
                raw_name = result[1] if len(result) > 1 else ""
                api_key = result[2] if len(result) > 2 else ""
                model = result[3] if len(result) > 3 else "deepseek-flash"
                self._create_named_session(raw_name, tool_choice, api_key=api_key, model=model)

        self.push_screen(
            NewSessionScreen(default_tool=default_tool, default_name=default_name),
            callback=_on_done,
        )

    def action_new_agent_session(self) -> None:
        self.action_switch_tab("tab-agents")
        try:
            inp = self._main_query("#agent-prompt-input", Input)
            raw_name = inp.value.strip()
            inp.value = ""
        except NoMatches:
            raw_name = ""
        selected = self._sessions_by_key.get(self._selected_session_key or "")
        tool_choice = selected.tool if selected is not None else "claude-code"
        clean_name = raw_name
        low_raw = raw_name.lower()
        if low_raw.startswith(("agy:", "ag:")):
            tool_choice = "antigravity"
            clean_name = raw_name.split(":", 1)[1].strip()
        elif low_raw.startswith(("cc:", "claude:")):
            tool_choice = "claude-code"
            clean_name = raw_name.split(":", 1)[1].strip()
        elif low_raw.startswith(("ds:", "deepseek:")):
            tool_choice = "deepseek"
            clean_name = raw_name.split(":", 1)[1].strip()
        self._create_named_session(clean_name, tool_choice)

    def _send_pty_voice_toggle(self, pty_sess: PtySession, tool: str, active: bool) -> None:
        """Forward native voice toggle to a live `claude-code` or `antigravity` PTY."""
        if not pty_sess.alive:
            return

        def _send_cr() -> None:
            if pty_sess.alive:
                pty_sess.write("\r")

        if active:
            pty_sess.write("/voice")
            self.set_timer(0.15, _send_cr)
        elif tool == "antigravity":
            # In Antigravity CLI, F7 hangs up the live voice session cleanly
            pty_sess.write("\x1b[18~")
        else:
            # In Claude Code CLI, `/voice` toggles voice mode off
            pty_sess.write("/voice")
            self.set_timer(0.15, _send_cr)

    def action_toggle_voice_mode(self) -> None:
        skey = self._selected_session_key
        if not skey:
            self.notify("Selecciona primero una sesión en Agentes.", severity="warning", timeout=2.0)
            return
        sess = self._sessions_by_key.get(skey)
        was_on = self.controller.is_voice_enabled(
            skey,
            telemetry_voice_active=bool(sess is not None and sess.voice_active),
        )
        active = self.controller.toggle_voice(skey, currently_active=was_on)
        pty_sess = self.controller.pty_sessions.get(skey)
        if pty_sess is not None and pty_sess.alive:
            tool = sess.tool if sess is not None else skey.split(":", 1)[0]
            self._send_pty_voice_toggle(pty_sess, tool, active)
        if active and sess and sess.last_assistant_text and not self.alerts.muted:
            self.controller.tts.speak(sess.last_assistant_text)
        self._last_session_sig = None
        self._last_action_btn_sig = None
        try:
            self._render_selected_session()
            self._update_agent_action_buttons()
        except NoMatches:
            pass
        if active:
            if pty_sess is not None and pty_sess.alive:
                label = "activado (/voice en CLI + cola TTS)"
            else:
                label = "activado (cola TTS · conecta CLI para dictado /voice)"
        else:
            label = "desactivado"
        self.notify(f"Modo voz {label}", timeout=2.0)

    def action_stop_agent_session(self) -> None:
        stopped_proc = self.controller.stop_active_process(self._selected_session_key)
        stopped_tts = self.controller.tts.stop()
        try:
            term = self._main_query("#agent-terminal-pane", AgentTerminalWidget)
            if term.pty_session and not term.pty_session.alive:
                term.attach_pty(None)
            if self.focused is term:
                try:
                    self._main_query("#agents-sessions-table", DataTable).focus()
                except NoMatches:
                    self.set_focus(None)
        except NoMatches:
            pass
        self._last_session_sig = None
        try:
            self._render_selected_session()
            self._update_agent_action_buttons()
        except NoMatches:
            pass
        if stopped_proc or stopped_tts:
            self.notify("Proceso / PTY / voz de sesión detenido.", timeout=2.0)
        else:
            self.notify("No hay proceso gestionado activo para detener.", timeout=1.5)

    def action_refresh_now(self) -> None:
        self._refresh_worker(force_slow=True, force_deps=True)
        self.notify("Snapshot actualizado", timeout=1.5)

    def action_run_verify(self) -> None:
        self._start_aos_command("verify", ["verify"])

    def action_run_scan(self) -> None:
        self._start_aos_command("scan", ["scan", "--dry-run"])

    def action_run_update(self) -> None:
        self._start_aos_command("update", ["update"])

    def action_run_sync(self) -> None:
        self._start_aos_command("sync", ["sync"])

    def action_run_refresh_cmd(self) -> None:
        self._start_aos_command("refresh", ["refresh"])

    def _set_tokens_breakdown_mode(self, mode: str) -> None:
        if mode not in ("cat", "models", "modules"):
            return
        self._tokens_breakdown_mode = mode
        self._apply_tokens_breakdown_mode()

    def _apply_tokens_breakdown_mode(self) -> None:
        mode = self._tokens_breakdown_mode
        titles = {
            "cat": "Desglose · Categoría",
            "models": "Desglose · Modelo",
            "modules": "Desglose · Módulo",
        }
        try:
            self._main_query("#tokens-breakdown-box").border_title = titles.get(mode, "Desglose")
            self._main_query("#tokens-cat-table").display = mode == "cat"
            self._main_query("#tokens-models-table").display = mode == "models"
            self._main_query("#tokens-modules-table").display = mode == "modules"
            self._main_query("#btn-tok-cat", Button).set_class(mode == "cat", "-active")
            self._main_query("#btn-tok-models", Button).set_class(mode == "models", "-active")
            self._main_query("#btn-tok-modules", Button).set_class(mode == "modules", "-active")
        except NoMatches:
            pass

    @on(Button.Pressed)
    def handle_runner_buttons(self, event: Button.Pressed) -> None:
        bid = event.button.id
        if bid == "btn-tok-cat":
            self._set_tokens_breakdown_mode("cat")
            return
        if bid == "btn-tok-models":
            self._set_tokens_breakdown_mode("models")
            return
        if bid == "btn-tok-modules":
            self._set_tokens_breakdown_mode("modules")
            return
        if bid == "btn-view-terminal":
            self._set_agent_right_mode("terminal")
            return
        if bid == "btn-view-inspector":
            self._set_agent_right_mode("inspector")
            return
        if bid == "btn-view-graph":
            self._set_agent_right_mode("graph")
            return
        if bid == "btn-view-log":
            self._set_agent_right_mode("log")
            return
        if bid == "btn-tasks-filter-session":
            self._set_tasks_filter("session")
            return
        if bid == "btn-tasks-filter-all":
            self._set_tasks_filter("all")
            return
        if bid == "btn-agent-attach":
            self.action_attach_agent_pty()
            return
        if bid == "btn-agent-zoom":
            self.action_toggle_zoom()
            return
        if bid == "btn-agent-new":
            self.action_open_new_session_modal()
            return
        if bid == "btn-agent-voice":
            self.action_toggle_voice_mode()
            return
        if bid == "btn-agent-stop":
            self.action_stop_agent_session()
            return
        mapping = {
            "btn-verify": ("verify", ["verify"]),
            "btn-scan": ("scan", ["scan", "--dry-run"]),
            "btn-update": ("update", ["update"]),
            "btn-doctor": ("doctor", ["doctor"]),
        }
        if bid in mapping:
            label, args = mapping[bid]
            self._start_aos_command(label, args)

    @on(Input.Submitted, "#agent-prompt-input")
    def handle_agent_prompt_submit(self, event: Input.Submitted) -> None:
        prompt = event.value.strip()
        if not prompt:
            return
        event.input.value = ""
        if prompt.lower() == "/voice":
            self.action_toggle_voice_mode()
            return
        if prompt.lower().startswith("/model "):
            sess = self._sessions_by_key.get(self._selected_session_key or "")
            if sess is not None and sess.tool == "deepseek":
                skey = f"{sess.tool}:{sess.session_id}"
                target = prompt.split(None, 1)[1].strip()
                try:
                    new_model = self.controller.set_deepseek_model(skey, target)
                    sess.meta = f"{new_model} (API)"
                    sess.activities.append(
                        AgentActivityItem(
                            timestamp=time.strftime("%H:%M:%S"),
                            agent="deepseek",
                            kind="info",
                            summary=f"Modelo cambiado a {new_model}",
                        )
                    )
                    self._last_session_sig = None
                    self._render_selected_session()
                    self.notify(f"Modelo DeepSeek: {new_model}", timeout=2.0)
                except ValueError as exc:
                    self.notify(str(exc), severity="warning", timeout=3.0)
                return
        self.controller.tts.stop()
        sess = self._sessions_by_key.get(self._selected_session_key or "")
        if sess is None:
            sess = self.controller.create_named_session("herdr-main")
            skey = f"{sess.tool}:{sess.session_id}"
            self._sessions_by_key[skey] = sess
            self._selected_session_key = skey
        else:
            skey = f"{sess.tool}:{sess.session_id}"
        pty_sess = self.controller.pty_sessions.get(skey)
        if pty_sess is not None and pty_sess.alive:
            pty_sess.write(prompt + "\r")
            try:
                self._main_query("#agent-terminal-pane", AgentTerminalWidget).refresh_viewport()
            except NoMatches:
                pass
            return
        self._session_prompt_worker(sess, prompt)

    def _on_plan_row(self, row_key: Any) -> None:
        if not self.is_mounted or not self.screen_stack:
            return
        key = str(row_key.value)
        if key in self._doc_paths and key != self._selected_doc_key:
            self._selected_doc_key = key
            try:
                self._render_selected_doc()
            except NoMatches:
                pass

    @on(DataTable.RowSelected, "#plans-table")
    def handle_plan_selected(self, event: DataTable.RowSelected) -> None:
        self._on_plan_row(event.row_key)

    @on(DataTable.RowHighlighted, "#plans-table")
    def handle_plan_highlighted(self, event: DataTable.RowHighlighted) -> None:
        self._on_plan_row(event.row_key)

    def _on_session_row(self, row_key: Any) -> None:
        if not self.is_mounted or not self.screen_stack:
            return
        key = str(row_key.value)
        if key in self._sessions_by_key and key != self._selected_session_key:
            self._selected_session_key = key
            self._last_session_sig = None
            try:
                self._render_selected_session()
                self._update_agent_action_buttons()
                self._sync_tasks_table()
            except NoMatches:
                pass

    @on(DataTable.RowSelected, "#agents-sessions-table")
    def handle_session_selected(self, event: DataTable.RowSelected) -> None:
        self._on_session_row(event.row_key)
        self.action_attach_agent_pty()

    @on(DataTable.RowHighlighted, "#agents-sessions-table")
    def handle_session_highlighted(self, event: DataTable.RowHighlighted) -> None:
        self._on_session_row(event.row_key)

    def _on_task_row(self, row_key: Any) -> None:
        if not self.is_mounted or not self.screen_stack:
            return
        key = str(row_key.value)
        if key in self._tasks_by_key and key != self._selected_task_key:
            self._selected_task_key = key
            self._last_task_tail_sig = None
            try:
                self._render_selected_task()
            except NoMatches:
                pass

    @on(DataTable.RowSelected, "#agents-tasks-table")
    def handle_task_selected(self, event: DataTable.RowSelected) -> None:
        self._on_task_row(event.row_key)
        if self._selected_task_key in self._tasks_by_key:
            self._set_agent_right_mode("log")

    @on(DataTable.RowHighlighted, "#agents-tasks-table")
    def handle_task_highlighted(self, event: DataTable.RowHighlighted) -> None:
        self._on_task_row(event.row_key)

    def _on_git_row(self, row_key: Any) -> None:
        if not self.is_mounted or not self.screen_stack:
            return
        path = str(row_key.value)
        if path != self._selected_git_path and self.snapshot and any(c.path == path for c in self.snapshot.git.changes):
            self._selected_git_path = path
            self._last_diff_sig = None
            self._diff_worker(path)

    @on(DataTable.RowSelected, "#git-files-table")
    def handle_git_file_selected(self, event: DataTable.RowSelected) -> None:
        self._on_git_row(event.row_key)

    @on(DataTable.RowHighlighted, "#git-files-table")
    def handle_git_file_highlighted(self, event: DataTable.RowHighlighted) -> None:
        self._on_git_row(event.row_key)

    @work(thread=True, exclusive=True, group="telemetry")
    def _refresh_worker(self, force_slow: bool = False, force_deps: bool = False) -> None:
        self._refreshing = True
        try:
            now = time.time()
            try:
                active_tab = self._main_query("#main-tabs", TabbedContent).active or "tab-overview"
            except Exception:
                active_tab = "tab-overview"
            run_slow = force_slow or (
                self.snapshot is not None
                and (now - self._last_slow_check_ts) >= _SLOW_CHECK_INTERVAL_SECONDS
            )
            git_focused = active_tab in ("tab-overview", "tab-git")
            run_git = (
                force_slow
                or self.snapshot is None
                or git_focused
                or (now - self._last_git_check_ts) >= _IDLE_GIT_INTERVAL_SECONDS
            )
            is_first_paint = self.snapshot is None and not force_slow
            run_tokens = not is_first_paint
            snap = collect_telemetry(
                self.project_root,
                claude_home=self.claude_home,
                antigravity_home=self.antigravity_home,
                prev_snapshot=self.snapshot,
                include_slow=run_slow,
                include_git=run_git,
                force_deps=force_deps,
                include_tokens=run_tokens,
            )
            if run_slow:
                self._last_slow_check_ts = now
            if run_git:
                self._last_git_check_ts = now
            if run_tokens:
                self._tokens_warmed = True
            if self._paused and self.snapshot is not None:
                return
            self.call_from_thread(self._apply_snapshot, snap)
            if is_first_paint and not self._tokens_warmed and not self._paused:
                self.call_from_thread(self.set_timer, 0.05, self._schedule_token_warmup)
        except Exception as exc:
            self.call_from_thread(
                self._push_event,
                LiveEvent(
                    timestamp=time.strftime("%H:%M:%S"),
                    level="error",
                    source="telemetry",
                    message=str(exc),
                ),
            )
        finally:
            self._refreshing = False

    def _schedule_token_warmup(self) -> None:
        if self.is_mounted and not self._paused and not self._refreshing and not self._tokens_warmed:
            self._refresh_worker(force_slow=False)

    def _push_event(self, ev: LiveEvent) -> None:
        self.events.append(ev)
        self.events = self.events[-120:]
        if not self.is_mounted or not self.screen_stack:
            return
        try:
            feed = self._main_query("#live-feed-log", RichLog)
            feed.write(format_live_event(ev))
        except NoMatches:
            pass

    def _apply_snapshot(self, snap: TelemetrySnapshot) -> None:
        if not self.is_mounted or not self.screen_stack:
            return
        prev = self.snapshot
        new_events = diff_snapshots(prev, snap)
        self.snapshot = snap

        self._pulse_history.append(len(new_events))
        self._pulse_history = self._pulse_history[-30:]

        for ev in new_events:
            self._push_event(ev)

        # Preserve live PTY status on snapshot sessions so snapshot & PTY ticks stay consistent
        for sess in snap.sessions:
            skey = f"{sess.tool}:{sess.session_id}"
            pty_s = self.controller.pty_sessions.get(skey)
            if pty_s is not None and pty_s.alive:
                st, reason = detect_terminal_agent_state(pty_s.screen)
                if st == "pending":
                    sess.status = "pending"
                    sess.pending_reason = reason or "Esperando acción en terminal"
                elif st == "running":
                    sess.status = "running"
                    sess.pending_reason = ""
                else:
                    sess.status = "active"
                    sess.pending_reason = ""

        # CA-4: Fire multi-channel pending alerts (TUI banner/toast + sound + OS toast)
        newly_pending = self.alerts.process_sessions(snap.sessions)
        for psess in newly_pending:
            reason = psess.pending_reason or "Esperando aprobación o respuesta"
            self.notify(f"! PENDING ({psess.title}): {reason}", severity="warning", timeout=5.0)

        # CA-6: Speak assistant response when `/voice` is active on a session
        if not self.alerts.muted:
            self.controller.sync_voice_sessions(snap.sessions)

        all_tabs = {
            "tab-overview",
            "tab-plans",
            "tab-agents",
            "tab-git",
            "tab-tokens",
        }
        self._dirty_tabs.update(all_tabs)

        try:
            with self.batch_update():
                self._update_header(snap)
                active_tab = self._main_query("#main-tabs", TabbedContent).active or "tab-overview"
                self._sync_tab(active_tab, snap)
        except NoMatches:
            return

    def _sync_tab(self, tab_id: str, snap: TelemetrySnapshot) -> None:
        """Lazily update only the requested tab (`CA-1`)."""
        if tab_id not in self._dirty_tabs:
            return
        self._dirty_tabs.discard(tab_id)
        try:
            with self.batch_update():
                if tab_id == "tab-overview":
                    self._update_overview(snap)
                elif tab_id == "tab-plans":
                    self._update_plans_tab(snap)
                elif tab_id == "tab-agents":
                    self._update_agents_tab(snap)
                elif tab_id == "tab-git":
                    self._update_git_tab(snap)
                elif tab_id == "tab-tokens":
                    self._update_tokens_tab(snap)
        except NoMatches:
            pass

    def _update_header(self, snap: TelemetrySnapshot) -> None:
        def _clip_right(text: str, limit: int) -> str:
            if len(text) <= limit:
                return text
            return text[: max(4, limit - 1)] + "…"

        ts_str = time.strftime("%H:%M:%S", time.localtime(snap.timestamp))
        info = Text(no_wrap=True, overflow="ellipsis")

        info.append(_clip_right(snap.project_root.name, 22), style="bold #f8fafc")
        if snap.git.available:
            info.append("  ⎇ ", style="#34d399")
            info.append(_clip_right(snap.git.branch, 18), style="bold #34d399")
            if snap.git.clean:
                info.append(" ✓", style="#64748b")
            else:
                info.append(f" ●{len(snap.git.changes)}", style="#d9b15f")

        info.append("  ")
        info.append_text(state_badge(snap.status_report.state))

        if self._paused:
            info.append("  || PAUSA", style="bold #fbbf24")
        elif self._runner_busy:
            info.append("  ▸ run", style="bold #fbbf24")
        if self.alerts.muted:
            info.append("  [MUTE]", style="#94a3b8")

        pending_list = [s for s in snap.sessions if s.status == "pending"]
        if pending_list:
            info.append(f"  ! {len(pending_list)} PENDING", style="bold #0b1120 on #fbbf24")

        ctx_pct = getattr(snap.tokens, "max_context_pct", 0.0) or 0.0
        if ctx_pct >= 80.0:
            info.append(f"  ▲ CTX {int(ctx_pct)}%", style="bold #0b1120 on #f87171")

        if snap.status_report.plan:
            p = snap.status_report.plan
            info.append("  ·  ", style="#475569")
            info.append(_clip_right(f"{p.path.stem} ({p.done}/{p.total})", 26), style="#8aa8cc")

        info.append(f"  ·  {ts_str}", style="#64748b")

        header_widget = self._main_query("#top-project", Static)
        header_widget.update(info)
        header_widget.tooltip = f"Working folder: {snap.project_root}"

    def _card_inner_width(self, selector: str) -> int:
        w = self._main_query(selector).size.width
        if w > 0:
            return max(18, w - 4)
        # Lazy-mounted tabs have width=0 on first activation frame; estimate from screen width.
        screen_w = self.size.width if self.size.width > 0 else 120
        if selector.startswith("#kpi-"):
            return max(18, ((screen_w - 7) // 4) - 4)
        return max(18, (screen_w * 2 // 5) - 6)

    def _update_overview(self, snap: TelemetrySnapshot) -> None:
        self._main_query("#kpi-plan", Static).update(format_kpi_plan(snap, self._card_inner_width("#kpi-plan")))
        self._main_query("#kpi-agents", Static).update(format_kpi_agents(snap, self._card_inner_width("#kpi-agents")))
        self._main_query("#kpi-git", Static).update(format_kpi_git(snap, self._card_inner_width("#kpi-git")))
        self._main_query("#kpi-health", Static).update(format_kpi_health(snap, self._card_inner_width("#kpi-health")))
        self._main_query("#dash-pulse-content", Static).update(
            format_pulse_and_distribution(
                snap,
                self._pulse_history,
                inner_width=self._card_inner_width("#dash-pulse-box"),
            )
        )

        phase_rows: List[Tuple[Optional[str], Sequence[Any]]] = []
        if snap.active_plans:
            plan = snap.active_plans[0]
            self._main_query("#dash-phases-box").border_title = f"Plan Activo · {plan.path.name} ({plan.done}/{plan.total})"
            found_next = False
            for idx, ph in enumerate(plan.phases):
                if ph.done:
                    badge = Text("✓ DONE ", style="bold #34d399")
                    label = Text(ph.text, style="#94a3b8")
                elif not found_next:
                    found_next = True
                    badge = Text("▸ NEXT ", style="bold #fbbf24")
                    label = Text(ph.text, style="bold #f8fafc")
                else:
                    badge = Text("○ WAIT ", style="#64748b")
                    label = Text(ph.text, style="#cbd5e1")
                phase_rows.append((f"ph-{idx}", (badge, label)))
        else:
            self._main_query("#dash-phases-box").border_title = "Plan Activo (ninguno)"
            phase_rows.append((None, (Text("·", style="#64748b"), Text("No hay planes activos en .aos/plans/active/", style="#94a3b8"))))
        self._sync_table("#dash-phases-table", phase_rows)

        agent_rows: List[Tuple[Optional[str], Sequence[Any]]] = []
        combined_tasks = list(self._runner_jobs) + list(snap.tasks)
        for sess in snap.sessions[:6]:
            agent_rows.append((
                f"s:{sess.tool}:{sess.session_id}",
                (
                    agent_badge(sess.tool),
                    " ".join(sess.title.split())[:30],
                    status_text(sess.status),
                    compact_age(sess.updated_at),
                ),
            ))
        for idx, task in enumerate(combined_tasks[:6]):
            agent_rows.append((
                f"t:{task.agent}:{task.session_id}:{task.id}:{idx}",
                (
                    agent_badge(task.agent),
                    Text(re.sub(r"\.log$", "", task.title or task.id)[:30], style="#94a3b8"),
                    status_text(task.status),
                    compact_age(task.updated_at),
                ),
            ))
        if not agent_rows:
            agent_rows.append((None, (Text("·", style="#64748b"), "Sin sesiones o tasks activas detectadas", "-", "-")))
        total_act = len(snap.sessions) + len(combined_tasks)
        self._main_query("#dash-agents-box").border_title = f"Sesiones & Tasks ({total_act})"
        self._sync_table("#dash-agents-table", agent_rows)

    def _update_plans_tab(self, snap: TelemetrySnapshot) -> None:
        prev_key = self._selected_doc_key
        self._doc_paths.clear()
        rows: List[Tuple[Optional[str], Sequence[Any]]] = []

        def _short(name: str) -> str:
            return name if len(name) <= 19 else name[:18] + "…"

        for p in snap.active_plans:
            key = f"plan:{p.path.name}"
            self._doc_paths[key] = p.path
            rows.append((key, (Text("PLAN", style="bold #d9b15f"), _short(p.path.name), f"{p.done}/{p.total}")))
        for spec in snap.specs:
            key = f"spec:{spec.path.name}"
            self._doc_paths[key] = spec.path
            st_lbl = "aprob." if spec.status.lower() == "approved" else spec.status[:7]
            rows.append((key, (Text(spec.kind.upper(), style="bold #8aa8cc"), _short(spec.path.name), st_lbl)))
        for adr in snap.adrs:
            key = f"adr:{adr.name}"
            self._doc_paths[key] = adr
            rows.append((key, (Text("ADR", style="bold #9aa59c"), _short(adr.name), "ok")))
        for g in snap.gotchas:
            gpath = Path(g["path"])
            if gpath.is_file():
                key = f"gotcha:{g['filename']}"
                self._doc_paths[key] = gpath
                sev = (g.get("severity") or "med").lower()
                sev_col = "#c46a6a" if sev in ("critical", "high") else "#d9b15f"
                rows.append((key, (Text("GOTCHA", style=f"bold {sev_col}"), _short(g["filename"]), sev[:6])))
        ledger_path = self.project_root / ".aos" / "knowledge" / "lessons" / "LEDGER.md"
        if ledger_path.is_file():
            key = "ledger:LEDGER.md"
            self._doc_paths[key] = ledger_path
            rows.append((key, (Text("LEDGER", style="bold #5ec49b"), "LEDGER.md", f"{len(snap.lessons)} lec")))
        for arch in snap.archived_plans[:15]:
            key = f"arch:{arch.name}"
            self._doc_paths[key] = arch
            rows.append((key, (Text("ARCH", style="#64748b"), _short(arch.name), "arch.")))

        self._main_query("#plans-list-box").border_title = f"Documentos .aos/ ({len(rows)})"

        if prev_key and prev_key in self._doc_paths:
            self._selected_doc_key = prev_key
        elif self._doc_paths:
            self._selected_doc_key = next(iter(self._doc_paths))

        self._sync_table("#plans-table", rows, preserve_key=self._selected_doc_key)
        self._render_selected_doc()

    def _render_selected_doc(self) -> None:
        if not self._selected_doc_key or self._selected_doc_key not in self._doc_paths:
            return
        path = self._doc_paths[self._selected_doc_key]
        try:
            content = path.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            content = f"No se pudo leer `{path}`: {exc}"
        if content.startswith("---"):
            parts = content.split("\n---", 1)
            if len(parts) == 2:
                content = parts[1].lstrip("\r\n")

        sig = (str(path), hash(content))
        if sig == self._last_doc_sig:
            return
        self._last_doc_sig = sig

        try:
            rel_path = str(path.relative_to(self.project_root)).replace("\\", "/")
        except ValueError:
            rel_path = str(path)

        doc_scroll = self._main_query("#plans-doc-scroll")
        doc_scroll.border_title = path.name
        doc_scroll.border_subtitle = rel_path
        self._main_query("#plans-markdown", Markdown).update(content)

    def _update_agents_tab(self, snap: TelemetrySnapshot) -> None:
        self._sessions_by_key.clear()
        sess_rows: List[Tuple[Optional[str], Sequence[Any]]] = []
        combined_sessions: List[AgentSessionInfo] = []
        seen_keys: Set[str] = set()
        for sess in snap.sessions:
            skey = f"{sess.tool}:{sess.session_id}"
            if skey in self.controller.named_sessions:
                self.controller.named_sessions[skey] = sess
            if skey not in seen_keys:
                combined_sessions.append(sess)
                seen_keys.add(skey)
        for skey, nsess in self.controller.named_sessions.items():
            if skey not in seen_keys:
                combined_sessions.insert(0, nsess)
                seen_keys.add(skey)

        seen_title_tool: Dict[Tuple[str, str], int] = {}
        for sess in combined_sessions:
            skey = f"{sess.tool}:{sess.session_id}"
            self._sessions_by_key[skey] = sess
            raw_title = " ".join(sess.title.split())
            if raw_title == sess.session_id[:12] and sess.activities:
                first_act = sess.activities[-1].summary
                raw_title = f"{sess.session_id[:8]} · {first_act}"
            title_txt = raw_title[:14]
            tt_key = (sess.tool, title_txt.lower())
            seen_title_tool[tt_key] = seen_title_tool.get(tt_key, 0) + 1
            if seen_title_tool[tt_key] > 1:
                title_txt = f"{raw_title[:9]} #{sess.session_id[:4]}"
            if self.controller.is_voice_enabled(skey, telemetry_voice_active=sess.voice_active):
                title_txt = f"~ {title_txt}"
            st_icon = "!" if sess.status == "pending" else ("▸" if sess.status in ("running", "active", "busy") else ("●" if sess.status == "recent" else "○"))
            st_color = "#fbbf24" if sess.status == "pending" else ("#34d399" if sess.status in ("running", "active", "busy") else ("#8aa8cc" if sess.status == "recent" else "#64748b"))
            age_cell = Text(f"{st_icon} {compact_age(sess.updated_at)}", style=st_color)
            sess_rows.append((
                skey,
                (
                    agent_badge(sess.tool),
                    Text(title_txt, style="#e2e8f0"),
                    age_cell,
                ),
            ))
        if not sess_rows:
            sess_rows.append((None, ("-", "Sin sesiones locales", "-")))

        if self._selected_session_key not in self._sessions_by_key:
            self._selected_session_key = next(iter(self._sessions_by_key), None)
        self._all_tasks = list(self._runner_jobs) + list(snap.tasks)
        self._main_query("#agents-sessions-box").border_title = f"Sesiones ({len(combined_sessions)})"
        self._sync_table("#agents-sessions-table", sess_rows, preserve_key=self._selected_session_key)
        self._render_selected_session()
        self._update_agent_action_buttons()
        self._sync_tasks_table()

    def _task_belongs_to_session(self, task: AgentTaskInfo, sess: Optional[AgentSessionInfo]) -> bool:
        if sess is None or not task.session_id:
            return False
        return (
            task.session_id == sess.session_id
            or sess.session_id.startswith(task.session_id)
            or task.session_id.startswith(sess.session_id)
        )

    def _sync_tasks_table(self) -> None:
        self._tasks_by_key.clear()
        sess = self._sessions_by_key.get(self._selected_session_key or "")
        session_tasks = [t for t in self._all_tasks if self._task_belongs_to_session(t, sess)]
        all_count = len(self._all_tasks)
        sess_count = len(session_tasks)

        try:
            self._main_query("#btn-tasks-filter-session", Button).label = f"Sesión ({sess_count})"
            self._main_query("#btn-tasks-filter-all", Button).label = f"Todas ({all_count})"
            self._main_query("#agents-tasks-box").border_title = f"Tasks de Sesión ({sess_count})"
        except NoMatches:
            pass

        visible_tasks = session_tasks if self._tasks_filter_mode == "session" else self._all_tasks[:120]
        col_w = self._main_query("#agents-col-right").size.width
        max_title_w = max(13, col_w - 20) if col_w > 26 else 15
        task_rows: List[Tuple[Optional[str], Sequence[Any]]] = []
        for idx, task in enumerate(visible_tasks):
            tkey = f"{task.agent}:{task.session_id}:{task.id}"
            if tkey in self._tasks_by_key:
                tkey = f"{tkey}:{idx}"
            self._tasks_by_key[tkey] = task
            task_rows.append((tkey, format_task_row_cells(task, max_title=max_title_w)))
        if not task_rows:
            empty_msg = "Sin tasks en esta sesión"
            task_rows.append((None, (empty_msg, "-", "-")))

        if self._selected_task_key not in self._tasks_by_key:
            self._selected_task_key = next(iter(self._tasks_by_key), None)
        self._sync_table("#agents-tasks-table", task_rows, preserve_key=self._selected_task_key)
        self._render_selected_task()

    def _render_selected_session(self) -> None:
        skey = self._selected_session_key or ""
        sess = self._sessions_by_key.get(skey)
        voice_on = bool(
            skey
            and self.controller.is_voice_enabled(
                skey,
                telemetry_voice_active=bool(sess is not None and sess.voice_active),
            )
        )
        live_pty = self.controller.pty_sessions.get(skey)
        mode = self._agent_right_mode
        is_compact = mode in ("terminal", "graph")
        sess_task_sig = (
            tuple(
                (
                    t.id,
                    t.status,
                    t.updated_at,
                    t.total_tokens,
                    t.tool_calls,
                    len(t.subagents),
                    tuple((p.status, len(p.agents)) for p in t.phases),
                )
                for t in self._all_tasks
                if self._task_belongs_to_session(t, sess)
            )
            if sess
            else ()
        )
        sig = (
            sess.tool,
            sess.session_id,
            sess.status,
            sess.pending_reason,
            voice_on,
            mode,
            live_pty is not None,
            live_pty.alive if live_pty is not None else False,
            len(sess.subagents),
            len(sess.workflows),
            len(sess.touched_files),
            len(sess.activities),
            sess.activities[-1].summary if sess.activities else "",
            sess_task_sig,
        ) if sess else None
        if sig == self._last_session_sig:
            return
        self._last_session_sig = sig

        self._main_query("#agents-session-summary", Static).update(
            format_session_detail_summary(sess, voice_enabled=voice_on, compact=is_compact)
        )
        center_w = self._main_query("#agents-col-center").size.width
        if center_w <= 20 and self.size.width > 80:
            center_w = self.size.width - 74
        bp_w = max(46, center_w - 6) if center_w > 24 else 58
        left_w = self._main_query("#agents-col-left").size.width
        side_w = max(28, left_w - 4) if left_w > 20 else 30

        # Put active session summary directly on the center border title
        try:
            right_box = self._main_query("#agents-right-box")
            summary_widget = self._main_query("#agents-session-summary", Static)
            if sess is not None:
                tag = "CC" if sess.tool == "claude-code" else ("DS" if sess.tool == "deepseek" else "AG")
                short_t = " ".join(sess.title.split())[:28]
                if mode == "graph":
                    right_box.border_title = f"Workflows & Subagentes · {tag} {short_t}"
                elif mode == "inspector":
                    right_box.border_title = f"Timeline & Detalle · {tag} {short_t}"
                elif mode == "log":
                    pass  # managed by _render_selected_task
                elif sess.status == "pending" and sess.pending_reason:
                    right_box.border_title = f"Terminal CLI · {tag} {short_t} (! PENDING: {sess.pending_reason[:34]})"
                else:
                    right_box.border_title = f"Terminal CLI · {tag} {short_t} ({sess.status})"
                pty_active_view = bool(live_pty is not None and live_pty.alive and mode == "terminal")
                summary_widget.display = bool((sess.status == "pending" or sess.pending_reason) and not pty_active_view)
            else:
                right_box.border_title = "Terminal CLI (PTY)"
                summary_widget.display = False
        except NoMatches:
            pass

        sess_tasks_for_bp = [
            tk for tk in self._all_tasks if self._task_belongs_to_session(tk, sess) and tk.kind in ("workflow", "subagent")
        ] + [tk for tk in (getattr(sess, "tasks", ()) if sess else ()) if tk.kind in ("workflow", "subagent")]
        has_delegation = bool(
            sess and (sess.workflows or sess.subagents or sess_tasks_for_bp)
        )

        try:
            term = self._main_query("#agent-terminal-pane", AgentTerminalWidget)
            canvas = self._main_query("#agent-center-canvas", RichLog)
            if mode == "terminal":
                if live_pty is not None:
                    term.attach_pty(live_pty)
                else:
                    term.pty_session = None
                    preview = Text()
                    if sess:
                        cli_info = self.controller.check_cli_availability(sess.tool)
                        if not cli_info["installed"]:
                            preview.append(f"  ▲ {cli_info['display_name']} no instalado (`{cli_info['binary']}` no está en PATH)\n", style="bold #fbbf24")
                            preview.append(f"  Instalar: {cli_info['install_display']}  ·  Enter / CLI para asistente\n", style="#8aa8cc")
                        else:
                            cli_hint = (
                                f"agy --conversation {sess.session_id[:8]}…"
                                if sess.tool == "antigravity"
                                else f"claude --resume {sess.session_id[:8]}…"
                            )
                            preview.append("  ○ Terminal desconectado · ", style="bold #94a3b8")
                            preview.append(f"{cli_hint}", style="#8aa8cc")
                            preview.append("   (", style="#475569")
                            preview.append("Enter", style="bold #d9b15f")
                            preview.append(" / ", style="#475569")
                            preview.append("CLI", style="bold #d9b15f")
                            preview.append(" conectar · ", style="#64748b")
                            preview.append("g", style="bold #a78bfa")
                            preview.append(" vista Grafo)\n", style="#64748b")
                        if has_delegation:
                            preview.append("  " + ("─" * min(bp_w - 2, 72)) + "\n", style="#1f2b3b")
                            bp_txt = format_subagent_graph(
                                sess,
                                list(self._sessions_by_key.values()),
                                list(self._all_tasks),
                                expanded=True,
                                width=max(42, bp_w - 3),
                            )
                            for ln in bp_txt.split("\n"):
                                preview.append("  ")
                                preview.append_text(ln)
                                preview.append("\n")
                        elif cli_info["installed"]:
                            preview.append("\n  • Sin workflows ni subagentes delegados en esta sesión (ejecución inline).\n", style="#64748b")
                    else:
                        preview.append("\n  Selecciona una sesión a la izquierda o pulsa '+ Nueva'.\n", style="#64748b")
                    term.set_idle_preview(preview)
            elif mode == "graph":
                canvas.clear()
                canvas.write(
                    format_subagent_graph(
                        sess,
                        list(self._sessions_by_key.values()),
                        list(self._all_tasks),
                        expanded=True,
                        width=bp_w,
                    ),
                    width=bp_w,
                )
            elif mode == "inspector":
                canvas.clear()
                canvas.write(format_session_detail_summary(sess, voice_enabled=voice_on, compact=False))
                canvas.write(Text("─" * min(bp_w, 76), style="#1f2b3b"))
                if sess and sess.activities:
                    for item in sess.activities:
                        canvas.write(format_activity_row(item))
                else:
                    canvas.write(Text("Sin eventos recientes en esta sesión.", style="#64748b"))
        except NoMatches:
            pass

        log = self._main_query("#agents-activity-log", RichLog)
        graph_log = self._main_query("#agents-graph-log", RichLog)
        graph_box = self._main_query("#agents-graph-box")
        log.clear()
        graph_log.clear()
        if not sess:
            graph_box.border_title = "Workflows & Subagentes"
            return
        wf_n = sum(1 for tk in sess.tasks if tk.kind == "workflow")
        sub_n = max(len(sess.subagents), sum(1 for tk in sess.tasks if tk.kind == "subagent"))
        if wf_n or sub_n:
            parts_cnt = []
            if wf_n:
                parts_cnt.append(f"{wf_n} wf")
            if sub_n:
                parts_cnt.append(f"{sub_n} sub")
            graph_box.border_title = f"Workflows & Agentes ({' · '.join(parts_cnt)})"
        else:
            graph_box.border_title = "Workflows & Subagentes"
        graph_log.write(
            format_subagent_graph(
                sess,
                list(self._sessions_by_key.values()),
                list(self._all_tasks),
                expanded=False,
                width=side_w,
            )
        )
        if not sess.activities:
            log.write(Text("Sin eventos recientes en esta sesión.", style="#64748b"))
            return
        for item in sess.activities:
            log.write(format_activity_row(item))

    def _render_selected_task(self) -> None:
        task = self._tasks_by_key.get(self._selected_task_key or "")
        box = self._main_query("#agents-log-box")
        right_box = self._main_query("#agents-right-box")
        log = self._main_query("#agents-task-log", RichLog)
        if not task:
            box.border_title = "Log de Task"
            if self._agent_right_mode == "log":
                right_box.border_title = "Detalle de Task"
                try:
                    canvas = self._main_query("#agent-center-canvas", RichLog)
                    canvas.clear()
                    canvas.write(Text("Selecciona un workflow o task a la derecha.", style="#64748b"))
                except NoMatches:
                    pass
            if self._last_task_tail_sig is not None or log.lines == []:
                log.clear()
                log.write(Text("Selecciona una task arriba para inspeccionar su detalle en vivo.", style="#64748b"))
                self._last_task_tail_sig = None
            return
        lines = list(task.tail_lines)
        sig = (
            task.agent,
            task.session_id,
            task.id,
            task.status,
            task.started_at,
            task.updated_at,
            len(lines),
            lines[-1] if lines else "",
            len(task.phases),
            len(task.subagents),
            self._agent_right_mode == "log",
        )
        if sig == self._last_task_tail_sig:
            return
        self._last_task_tail_sig = sig
        hdr_title = format_task_log_header(task)
        box.border_title = hdr_title
        col_r_w = self._main_query("#agents-col-right").size.width
        side_log_w = max(28, col_r_w - 4) if col_r_w > 20 else 32
        log.clear()
        for line_renderable in format_task_detail_lines(task, width=side_log_w):
            log.write(line_renderable)
        if self._agent_right_mode == "log":
            right_box.border_title = hdr_title
            try:
                center_w = self._main_query("#agents-col-center").size.width
                bp_w = max(54, center_w - 6) if center_w > 30 else 68
                canvas = self._main_query("#agent-center-canvas", RichLog)
                canvas.clear()
                for line_renderable in format_task_detail_lines(task, width=bp_w):
                    canvas.write(line_renderable)
            except NoMatches:
                pass

    @work(thread=True, exclusive=True, group="agent-prompt")
    def _session_prompt_worker(self, sess: AgentSessionInfo, prompt: str) -> None:
        skey = f"{sess.tool}:{sess.session_id}"
        now_hms = time.strftime("%H:%M:%S")
        sess.status = "running"
        sess.pending_reason = ""
        sess.updated_at = time.time()
        sess.activities.append(AgentActivityItem(timestamp=now_hms, agent="user", kind="prompt", summary=f"Prompt: {prompt}"))

        def _on_start() -> None:
            self._last_session_sig = None
            self._push_event(LiveEvent(now_hms, "info", sess.tool, f"Prompt -> {sess.title}: {prompt[:48]}"))
            try:
                self._render_selected_session()
            except NoMatches:
                pass

        self.call_from_thread(_on_start)

        if sess.tool == "deepseek":
            last_assistant: Optional[str] = None
            try:
                resp = self.controller.run_deepseek_turn(skey, prompt)
                last_assistant = resp.content
                sess.last_assistant_text = resp.content
                for line in (resp.content or "(sin contenido)").splitlines():
                    sess.activities.append(
                        AgentActivityItem(
                            timestamp=time.strftime("%H:%M:%S"),
                            agent="deepseek",
                            kind="stream",
                            summary=line,
                        )
                    )
                u = resp.usage
                sess.activities.append(
                    AgentActivityItem(
                        timestamp=time.strftime("%H:%M:%S"),
                        agent="deepseek",
                        kind="info",
                        summary=f"[{resp.model} · in={u.prompt_tokens} (hit={u.prompt_cache_hit_tokens}) out={u.completion_tokens} think={u.reasoning_tokens} · ~${u.estimated_cost_usd:.6f}]",
                    )
                )
            except Exception as exc:
                sess.activities.append(
                    AgentActivityItem(
                        timestamp=time.strftime("%H:%M:%S"),
                        agent="deepseek",
                        kind="error",
                        summary=f"Error DeepSeek: {exc}",
                    )
                )
            finally:
                sess.status = "active"
                ds_state = self.controller.deepseek_sessions.get(skey) or {}
                sess.meta = f"{ds_state.get('model', 'deepseek-flash')} (API)"
                sess.updated_at = time.time()
                if last_assistant and self.controller.is_voice_enabled(skey, telemetry_voice_active=sess.voice_active) and not self.alerts.muted:
                    self.controller.tts.speak(last_assistant)
                self.call_from_thread(self._refresh_session_stream_view)
            return

        is_resume = sess.meta != "nueva (TUI)"
        cmd = self.controller.build_prompt_command(
            tool=sess.tool,
            prompt=prompt,
            session_id=sess.session_id,
            session_name=sess.title if not is_resume else None,
            resume=is_resume,
        )

        env = os.environ.copy()
        env["PYTHONUTF8"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"

        last_assistant: Optional[str] = None
        try:
            with subprocess.Popen(
                cmd,
                cwd=str(self.project_root),
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                env=env,
            ) as proc:
                self.controller.active_proc = proc
                self.controller.active_session_key = skey
                if proc.stdout is not None:
                    for raw_line in proc.stdout:
                        disp_lines, asst_txt = self.controller.parse_stream_json_line(raw_line)
                        if asst_txt:
                            last_assistant = asst_txt
                            sess.last_assistant_text = asst_txt
                        for dln in disp_lines:
                            sess.activities.append(
                                AgentActivityItem(
                                    timestamp=time.strftime("%H:%M:%S"),
                                    agent=sess.tool,
                                    kind="stream",
                                    summary=f"Stream: {dln}",
                                )
                            )
                        if disp_lines:
                            self.call_from_thread(self._refresh_session_stream_view)
                proc.wait()
        except OSError as exc:
            sess.activities.append(
                AgentActivityItem(
                    timestamp=time.strftime("%H:%M:%S"),
                    agent=sess.tool,
                    kind="error",
                    summary=f"Error: {exc}",
                )
            )
        finally:
            self.controller.active_proc = None
            self.controller.active_session_key = None
            sess.status = "active"
            sess.meta = "activa (TUI)"
            sess.updated_at = time.time()
            if last_assistant and self.controller.is_voice_enabled(skey, telemetry_voice_active=sess.voice_active) and not self.alerts.muted:
                self.controller.tts.speak(last_assistant)
            try:
                self.call_from_thread(self._refresh_session_stream_view)
            except RuntimeError:
                pass

    def _refresh_session_stream_view(self) -> None:
        if not self.is_mounted or not self.screen_stack:
            return
        self._last_session_sig = None
        try:
            self._render_selected_session()
        except NoMatches:
            pass

    def _update_git_tab(self, snap: TelemetrySnapshot) -> None:
        git_rows: List[Tuple[Optional[str], Sequence[Any]]] = []
        self._git_changes_by_path.clear()
        if not snap.git.available:
            git_rows.append((None, ("-", "No es un repositorio Git")))
        elif not snap.git.changes:
            git_rows.append((None, (Text("✓", style="bold #34d399"), "Árbol de trabajo limpio")))
        else:
            for ch in snap.git.changes:
                self._git_changes_by_path[ch.path] = ch
                code_str = ch.code.strip() or "?"
                if "U" in code_str or code_str in ("AA", "DD"):
                    color = "#c46a6a"
                    flag_txt = f"!{code_str}"
                elif "R" in code_str or "C" in code_str:
                    color = "#8aa8cc"
                    flag_txt = code_str
                elif "?" in code_str or "A" in code_str:
                    color = "#5ec49b"
                    flag_txt = code_str
                elif "D" in code_str:
                    color = "#c46a6a"
                    flag_txt = code_str
                else:
                    color = "#d9b15f"
                    flag_txt = code_str
                disp_path = f"{ch.orig_path} → {ch.path}" if ch.orig_path else ch.path
                git_rows.append((ch.path, (Text(flag_txt, style=f"bold {color}"), disp_path)))

        self._main_query("#git-files-box").border_title = f"Cambios en Workspace ({len(snap.git.changes)})"
        self._main_query("#git-commits-box").border_title = f"Commits Recientes ({len(snap.git.recent_commits)})"

        valid_paths = {ch.path for ch in snap.git.changes}
        if self._selected_git_path not in valid_paths:
            self._selected_git_path = snap.git.changes[0].path if snap.git.changes else None
            self._last_diff_sig = None

        self._sync_table("#git-files-table", git_rows, preserve_key=self._selected_git_path)

        commits_log = self._main_query("#git-commits-log", RichLog)
        commits_log.clear()
        for c in snap.git.recent_commits:
            commits_log.write(format_git_commit_line(c))

        if self._selected_git_path:
            self._diff_worker(self._selected_git_path)
        else:
            diff_box = self._main_query("#git-diff-box")
            diff_box.border_title = "Diff del Archivo Seleccionado"
            diff_box.border_subtitle = ""
            diff_log = self._main_query("#git-diff-log", RichLog)
            diff_log.clear()
            diff_log.write(Text("Sin cambios pendientes para mostrar.", style="#64748b"))

    @work(thread=True, exclusive=True, group="git-diff")
    def _diff_worker(self, rel_path: str) -> None:
        ch = self._git_changes_by_path.get(rel_path)
        orig = ch.orig_path if ch is not None else ""
        code = ch.code if ch is not None else ""
        diff_text = read_git_file_diff(self.project_root, rel_path, orig_path=orig)
        self.call_from_thread(self._apply_git_diff, rel_path, diff_text, orig, code)

    def _apply_git_diff(self, rel_path: str, diff_text: str, orig_path: str = "", status_code: str = "") -> None:
        if not self.is_mounted or not self.screen_stack:
            return
        # Guard against stale background worker completing after user moved cursor
        if rel_path != self._selected_git_path:
            return
        try:
            diff_box = self._main_query("#git-diff-box")
            diff_log = self._main_query("#git-diff-log", RichLog)
            avail_w = (diff_log.size.width - 2) if diff_log.size.width > 20 else max(50, int(self.size.width * 0.56) - 6)
            sig = (rel_path, orig_path, status_code, avail_w, hash(diff_text))
            if sig == self._last_diff_sig:
                return
            self._last_diff_sig = sig

            title_path = f"{orig_path} → {rel_path}" if orig_path else rel_path
            diff_box.border_title = f"Diff · {title_path}"
            added, removed, hunks = diff_stats(diff_text)
            kind = classify_diff_kind(diff_text, status_code)
            lang = "" if kind == "binario" else detect_diff_language(rel_path)
            sub_parts: List[str] = []
            if lang:
                sub_parts.append(f"[bold #8aa8cc]{lang}[/]")
            if kind:
                k_col = "#f87171" if kind in ("conflicto", "eliminado", "binario") else ("#38bdf8" if kind in ("renombrado", "copiado", "symlink") else "#34d399")
                sub_parts.append(f"[bold {k_col}]{kind}[/]")
            if added or removed or hunks > 0:
                sub_parts.append(f"[bold #34d399]+{added}[/] [bold #f87171]−{removed}[/]")
            if hunks > 0:
                h_lbl = "hunk" if hunks == 1 else "hunks"
                sub_parts.append(f"[dim]{hunks} {h_lbl}[/]")
            sub_parts.append("[dim]z Zoom[/]")
            diff_box.border_subtitle = " · ".join(sub_parts)

            diff_log.clear()
            for line_text in format_diff_lines(diff_text, rel_path=rel_path, max_width=avail_w):
                diff_log.write(line_text)
        except NoMatches:
            pass

    def _update_tokens_tab(self, snap: TelemetrySnapshot) -> None:
        self._main_query("#kpi-tok-in", Static).update(format_kpi_tok_input(snap, self._card_inner_width("#kpi-tok-in")))
        self._main_query("#kpi-tok-cache", Static).update(format_kpi_tok_cache(snap, self._card_inner_width("#kpi-tok-cache")))
        self._main_query("#kpi-tok-out", Static).update(format_kpi_tok_output(snap, self._card_inner_width("#kpi-tok-out")))
        self._main_query("#kpi-tok-ctx", Static).update(format_kpi_tok_context(snap, self._card_inner_width("#kpi-tok-ctx")))

        tok = snap.tokens
        total_billable = max(1, tok.input_tokens + tok.output_tokens)

        cat_rows: List[Tuple[Optional[str], Sequence[Any]]] = []
        for c in tok.by_category:
            pct = int(round((c.total_tokens / total_billable) * 100)) if (tok.input_tokens + tok.output_tokens) else 0
            cat_rows.append((
                f"cat:{c.name}",
                (
                    Text(c.name, style="bold #f8fafc"),
                    format_tokens_compact(c.input_tokens),
                    format_tokens_compact(c.output_tokens),
                    Text(format_tokens_compact(c.total_tokens), style="bold #d9b15f"),
                    f"{pct}%",
                    token_bar(c.total_tokens, total_billable, width=10, color="#d9b15f"),
                ),
            ))
        if not cat_rows:
            cat_rows.append((None, ("Sin datos de tokens", "-", "-", "-", "-", "-")))
        self._sync_table("#tokens-cat-table", cat_rows)

        model_rows: List[Tuple[Optional[str], Sequence[Any]]] = []
        for idx, m in enumerate(tok.by_model[:15]):
            pct = int(round((m.total_tokens / total_billable) * 100)) if (tok.input_tokens + tok.output_tokens) else 0
            m_color = "#d9b15f" if m.category == "claude-code" else "#8aa8cc"
            model_rows.append((
                f"mdl:{m.name}:{idx}",
                (
                    Text(m.name.lower()[:26], style=f"bold {m_color}"),
                    str(m.calls),
                    format_tokens_compact(m.input_tokens),
                    format_tokens_compact(m.output_tokens),
                    f"{pct}%",
                    token_bar(m.total_tokens, total_billable, width=8, color=m_color),
                ),
            ))
        if not model_rows:
            model_rows.append((None, ("Sin modelos registrados", "-", "-", "-", "-", "-")))
        self._sync_table("#tokens-models-table", model_rows)

        tool_rows: List[Tuple[Optional[str], Sequence[Any]]] = []
        for idx, c in enumerate(tok.by_tool[:25]):
            pct = int(round((c.total_tokens / total_billable) * 100)) if (tok.input_tokens + tok.output_tokens) else 0
            tool_rows.append((
                f"tool:{c.name}:{idx}",
                (
                    Text(c.name, style="bold #e2e8f0"),
                    str(c.calls),
                    format_tokens_compact(c.input_tokens),
                    format_tokens_compact(c.output_tokens),
                    f"{pct}%",
                    token_bar(c.total_tokens, total_billable, width=8, color="#c46a6a"),
                ),
            ))
        if not tool_rows:
            tool_rows.append((None, ("Sin tools registradas", "-", "-", "-", "-", "-")))
        self._sync_table("#tokens-tools-table", tool_rows)

        sess_rows: List[Tuple[Optional[str], Sequence[Any]]] = []
        for idx, s in enumerate(tok.by_session[:20]):
            if s.cost_usd > 0:
                cost_s = f"~${s.cost_usd:.2f}" if s.cost_estimated else f"${s.cost_usd:.2f}"
            else:
                cost_s = "-"
            sess_rows.append((
                f"tsess:{s.tool}:{s.session_id}:{idx}",
                (
                    agent_badge(s.tool),
                    " ".join(s.title.split())[:22],
                    format_tokens_compact(s.input_tokens),
                    format_tokens_compact(s.cache_read_tokens),
                    format_tokens_compact(s.output_tokens),
                    format_tokens_compact(s.context_window_tokens),
                    cost_s,
                ),
            ))
        if not sess_rows:
            sess_rows.append((None, ("-", "Sin sesiones con tokens", "-", "-", "-", "-", "-")))
        self._sync_table("#tokens-sessions-table", sess_rows)

        total_mod_tokens = max(1, sum(m.total_tokens for m in tok.by_module))
        mod_rows: List[Tuple[Optional[str], Sequence[Any]]] = []
        for idx, m in enumerate(tok.by_module[:20]):
            pct = int(round((m.total_tokens / total_mod_tokens) * 100)) if tok.by_module else 0
            mod_rows.append((
                f"mod:{m.name}:{idx}",
                (
                    Text(m.name[:24], style="bold #9aa59c"),
                    str(m.calls),
                    format_tokens_compact(m.input_tokens),
                    format_tokens_compact(m.output_tokens),
                    f"{pct}%",
                    token_bar(m.total_tokens, total_mod_tokens, width=8, color="#9aa59c"),
                ),
            ))
        if not mod_rows:
            mod_rows.append((None, ("Sin módulos atribuidos aún", "-", "-", "-", "-", "-")))
        self._sync_table("#tokens-modules-table", mod_rows)

        harness_rows: List[Tuple[Optional[str], Sequence[Any]]] = []
        for idx, w in enumerate(tok.harness_weights):
            cls_color = "#d9b15f" if w.cost_class == "always-on" else ("#8aa8cc" if w.cost_class == "on-demand" else ("#9aa59c" if w.cost_class == "knowledge" else "#94a3b8"))
            area_lbl = w.area if len(w.area) <= 24 else w.area[:23] + "…"
            harness_rows.append((
                f"hw:{idx}",
                (
                    area_lbl,
                    Text(w.cost_class, style=cls_color),
                    str(w.files),
                    Text(format_tokens_compact(w.est_tokens), style="bold #f8fafc"),
                ),
            ))
        if not harness_rows:
            harness_rows.append((None, ("Sin artefactos .aos/", "-", "-", "-")))
        self._sync_table("#tokens-harness-table", harness_rows)
        try:
            self._main_query("#tokens-harness-box").border_subtitle = format_rtk_gain_banner(tok.rtk_gain).plain
        except NoMatches:
            pass

    def _start_aos_command(self, label: str, aos_args: List[str]) -> None:
        if self._runner_busy:
            self.notify("Ya hay un comando ejecutándose en Consola.", severity="warning", timeout=2.0)
            return
        self.action_switch_tab("tab-console")
        self._runner_busy = True
        self._run_aos_worker(label, aos_args)

    @work(thread=True, exclusive=True, group="runner")
    def _run_aos_worker(self, label: str, aos_args: List[str]) -> None:
        cmd = [sys.executable, "-m", "dass_aos", *aos_args]
        cmd_str = f"aos {' '.join(aos_args)}"
        started = time.time()
        job = AgentTaskInfo(
            id=f"{label}-{int(started)}",
            agent="tui-runner",
            status="running",
            title=cmd_str,
            updated_at=started,
            tail_lines=[],
        )

        def _begin() -> None:
            self._runner_jobs.insert(0, job)
            self._runner_jobs = self._runner_jobs[:10]
            if not self.is_mounted or not self.screen_stack:
                return
            try:
                self._main_query("#runner-status-bar", Static).update(
                    f"[bold #fbbf24]▸ EJECUTANDO[/]  {cmd_str}"
                )
                rlog = self._main_query("#runner-log", RichLog)
                rlog.clear()
                hdr = Text()
                hdr.append(f"{time.strftime('%H:%M:%S')}  ", style="#64748b")
                hdr.append("▸ ", style="bold #d9b15f")
                hdr.append(cmd_str, style="bold #f8fafc")
                rlog.write(hdr)
                rlog.write(Text(""))
            except NoMatches:
                pass
            self._push_event(LiveEvent(time.strftime("%H:%M:%S"), "info", "runner", f"Iniciado: {cmd_str}"))

        self.call_from_thread(_begin)

        env = os.environ.copy()
        env["PYTHONUTF8"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUNBUFFERED"] = "1"  # keep our prints in order with child tool output
        env["FORCE_COLOR"] = "1"

        exit_code = 1
        try:
            with subprocess.Popen(
                cmd,
                cwd=str(self.project_root),
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                env=env,
            ) as proc:
                self._active_proc = proc
                if proc.stdout is not None:
                    for line in proc.stdout:
                        clean = line.rstrip("\r\n")
                        self.call_from_thread(self._append_runner_line, job, clean)
                exit_code = proc.wait()
        except Exception as exc:
            err_line = f"[runner error] {exc}"
            self.call_from_thread(self._append_runner_line, job, err_line)
            exit_code = 1
        finally:
            self._active_proc = None
            elapsed = time.time() - started
            try:
                self.call_from_thread(self._finish_runner, job, cmd_str, exit_code, elapsed)
            except RuntimeError:
                # App event loop already closed during shutdown.
                self._runner_busy = False

    def _append_runner_line(self, job: AgentTaskInfo, line: str) -> None:
        job.tail_lines.append(line)
        if len(job.tail_lines) > 200:
            job.tail_lines = job.tail_lines[-200:]
        job.updated_at = time.time()
        if not self.is_mounted or not self.screen_stack:
            return
        try:
            self._main_query("#runner-log", RichLog).write(format_output_line(line))
        except NoMatches:
            pass

    def _finish_runner(self, job: AgentTaskInfo, cmd_str: str, exit_code: int, elapsed: float) -> None:
        job.status = "finished" if exit_code == 0 else "failed"
        job.updated_at = time.time()
        self._runner_busy = False
        if exit_code == 0:
            banner = f"[bold #34d399]✓ PASSED[/]  {cmd_str}  [dim]({elapsed:.1f}s · código 0)[/]"
            self._push_event(LiveEvent(time.strftime("%H:%M:%S"), "success", "runner", f"OK ({elapsed:.1f}s): {cmd_str}"))
            if self.is_mounted:
                self.notify(f"✓ {cmd_str} ({elapsed:.1f}s)", timeout=2.5)
        else:
            banner = f"[bold #f87171]✖ FAILED[/]  {cmd_str}  [dim]({elapsed:.1f}s · código {exit_code})[/]"
            self._push_event(LiveEvent(time.strftime("%H:%M:%S"), "error", "runner", f"Falló ({exit_code}): {cmd_str}"))
            if self.is_mounted:
                self.notify(f"✖ {cmd_str} falló ({exit_code})", severity="error", timeout=3.5)
        if self.is_mounted and self.screen_stack:
            try:
                self._main_query("#runner-status-bar", Static).update(banner)
            except NoMatches:
                pass
            self._refresh_worker(force_slow=True)
