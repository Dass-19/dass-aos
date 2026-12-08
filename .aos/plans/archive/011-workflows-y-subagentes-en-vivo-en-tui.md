---
id: 202611261512
type: plan
status: completed
priority: high
tags: [plan/feature, tui, workflows, subagents, claude-code, antigravity]
created: 2026-11-26
prd: .aos/specs/003-tui-v2-lazy-loading-workflows-alertas-pending-control-de-sesiones-y-voz.prd.md
trd: .aos/specs/003-tui-v2-lazy-loading-workflows-alertas-pending-control-de-sesiones-y-voz.trd.md
---

# Plan: Feature — Workflows y Subagentes en Vivo en TUI

> Objetivo (Definition of Done): Capturar íntegramente en `dass_aos/telemetry.py` los workflows multi-fase y subagentes de Claude Code (`<session>/workflows/wf_*.json`, `input.script` con `export const meta`, `<session>/subagents/workflows/<run_id>/journal.jsonl` + `agent-*.meta.json`/`.jsonl`) y Antigravity (`run_workflow` / `invoke_subagent`), y rediseñar su presentación en `3 · Agentes & Tasks` (`widgets.py`, `app.py`, `styles.tcss`) con barras de fases, tarjetas/árbol sin truncados rotos, vista Blueprint a ancho completo (en preview desconectado, modo `Grafo (g)` y `Zoom (z)`), tabla de Tasks priorizada con iconos semánticos e inspector detallado en `Log de Task`.

## Contexto y Archivos Afectados
- PRD: `.aos/specs/003-tui-v2-lazy-loading-workflows-alertas-pending-control-de-sesiones-y-voz.prd.md` (`CA-3`, `CA-8`)
- TRD: `.aos/specs/003-tui-v2-lazy-loading-workflows-alertas-pending-control-de-sesiones-y-voz.trd.md` (`Contratos`, `Modelo de datos`)
- Archivos previstos:
  - `dass_aos/telemetry.py`
  - `dass_aos/tui/widgets.py`
  - `dass_aos/tui/app.py`
  - `dass_aos/tui/pty_terminal.py`
  - `dass_aos/tui/styles.tcss`
  - `tests/test_telemetry.py`
  - `tests/test_tui.py`
- ADRs vinculados: `ADR-008` (enrutado por riesgo), `ADR-010` (TUI opcional y telemetría local stdlib), `ADR-011` (PTY embebido).
- Gotchas a considerar:
  - `windows-cp1252-encoding.md`: lectura UTF-8 explícita con `errors="replace"` en JSON/JSONL/JS.
  - `tokens-por-proyecto-atribucion.md`: atribuir tokens de `wf_*.json` completados y `subagents/workflows/*/*.jsonl` en vuelo sin releer cientos de MB en frío.
- Contratos a crear/actualizar: internos en `dass_aos/telemetry.py` (`WorkflowAgentNode`, `WorkflowPhaseInfo`, campos opcionales en `AgentTaskInfo`).
- Riesgo (ADR-008): **Medio** (UI interactiva con estado y parser defensivo de artefactos de sesión en disco, sin migraciones ni contratos HTTP externos) → revisión `adversarial-review` de **1 lente** (`Correctitud, rendimiento y UX de estado TUI`) con recibo.

## Fases de Ejecución Atómica
> Cada fase termina con su línea `Gate:` (comando exacto y resultado esperado). Una fase no empieza hasta que la anterior la pasa.

- [x] Fase 1: Telemetría enriquecida de Workflows, Fases y Subagentes (`dass_aos/telemetry.py`, `tests/test_telemetry.py`) — test RED visto fallar (`AssertionError: True is not false` en `workflow: workflow`) y llevado a GREEN (20/20 tests en `tests.test_telemetry`). Extrae `wf_*.json`, `export const meta`, `journal.jsonl` en vuelo, fallos enmascarados bajo `status: "completed"` (`workflow_agent.state == "error"`), resúmenes truncados a mitad de JSON, deduplicación por `taskId`/`toolUseId`, prioridad sobre `tool-results/*.txt` y atribución rápida de `totalTokens` en `snap.tokens`.
  - Gate: `python -m unittest tests.test_telemetry -v` → 20 tests OK.

- [x] Fase 2: Rediseño Visual de Workflows, Subagentes y Tasks en TUI (`dass_aos/tui/widgets.py`, `dass_aos/tui/app.py`, `dass_aos/tui/pty_terminal.py`, `dass_aos/tui/styles.tcss`, `tests/test_tui.py`) — test RED visto fallar (`ImportError` / `AssertionError`) y llevado a GREEN (30/30 tests en `tests.test_tui`). Añade `workflow_phase_bar`, `format_subagent_graph(expanded=False|True)` (árbol compacto + Blueprint de estudio), `format_task_row_cells`, `format_task_detail_lines`, píldoras `#agent-view-bar` (`Terminal` · `Grafo (g)` · `Timeline` · `Detalle`) y `#tasks-filter-bar` (`Sesión` · `Todas`), `#agent-center-canvas` y Blueprint embebido en `set_idle_preview` cuando el PTY está desconectado.
  - Gate: `python -m unittest tests.test_tui -v` y `python -m dass_aos verify` → 179 tests OK + `ruff check .` limpio.

- [x] Fase 3: Verificación en Vivo (`live-verify`), Revisión con Recibo (`adversarial-review`) y Cierre — 3 rondas de `live-verify` contra la sesión real `f07be7f2` de `ms-project-ube-itb` (6 workflows, 114 subagentes) con capturas PNG verificadas visualmente (`tab3_final_default.png` y `tab3_final_graph.png`); `adversarial-review` de 1 lente con 7 hallazgos confirmados y corregidos en una sola pasada; `aos verify`, `aos scan --dry-run` y `aos doctor` en verde.
  - Gate: `aos verify` (179 OK), `aos scan --dry-run` (OK) y `aos doctor` (0 errores · 0 avisos).

## Registro de Preguntas y Decisiones (Discovery Trail)
- **Pregunta:** Cómo aprovechar el espacio de `3 · Agentes & Tasks` para mostrar workflows multi-fase y subagentes sin sacrificar la terminal PTY embebida.
- **Opciones:** (1) Vista dual adaptativa: árbol compacto con barras de fases a la izquierda + Blueprint completo en el panel central cuando el PTY está desconectado o al activar `Grafo (g)` / `Detalle` / `Zoom (z)` + inspector rico en `Log de Task`; (2) Solo texto plano en el panel izquierdo de 32 columnas; (3) Nueva pestaña 7 separada.
- **Decisión:** **Opción 1 (Vista dual adaptativa)**.
- **Fecha:** 2026-11-26

## Recibo de Revisión (RDD)
- Candidato: `afbfc9d9fa6ffc157803d122431c7432c99a53e6` · 9 archivos · 2026-11-26 15:37
- Archivos: `.aos/specs/003-tui-v2-lazy-loading-workflows-alertas-pending-control-de-sesiones-y-voz.prd.md`, `.aos/specs/003-tui-v2-lazy-loading-workflows-alertas-pending-control-de-sesiones-y-voz.trd.md`, `.aos/plans/active/011-workflows-y-subagentes-en-vivo-en-tui.md`, `dass_aos/telemetry.py`, `dass_aos/tui/app.py`, `dass_aos/tui/styles.tcss`, `dass_aos/tui/widgets.py`, `tests/test_telemetry.py`, `tests/test_tui.py`
- Tier: medio (riesgo nombrado: UI interactiva con estado en `tab-agents` y parser defensivo de artefactos de sesión en disco)
- Lentes: 1 (`Correctitud, rendimiento y UX de estado TUI` — subagente `1c897f03-0d2b-423c-905d-2c8769dd93a3`)

### Acuse
- Candidato revisado: `afbfc9d9fa6ffc157803d122431c7432c99a53e6` · tier medio · lentes 1 (`aos-reviewer`)
- Confirmados: 7
  1. `high` · `dass_aos/telemetry.py:2585` — pérdida de tokens de workflows completados en `snap.tokens` (`adjusted_fix`: agregar `totalTokens`/`defaultModel` desde `wf_*.json` vía `_read_completed_wf_token_meta` sin leer cientos de MB de `agent-*.jsonl`).
  2. `medium` · `dass_aos/tui/app.py:848` / `pty_terminal.py:1546` — `refresh_viewport()` sobrescribía el Blueprint desconectado al redimensionar o cambiar vista (`set_idle_preview`).
  3. `medium` · `dass_aos/tui/app.py:1918` — `_render_selected_session()` se llamaba antes de poblar `_all_tasks` y `sig` omitía cambios internos de fases/agentes.
  4. `medium` · `dass_aos/tui/app.py:1128` — `z` con foco en `#agents-graph-log` abría PTY en lugar de hacer zoom al Grafo.
  5. `medium` · `dass_aos/telemetry.py:1453` — conversiones `int`/`float` e iteraciones sobre `logs`/`workflowProgress` sin defensas `_safe_int`/`_safe_float`.
  6. `medium` · `dass_aos/telemetry.py:2576` — `is_dir()`/`iterdir()` en `subagents/workflows` sin `try/except OSError`.
  7. `low` · `dass_aos/telemetry.py:1714` — firma `_STAT_CACHE` con `[:24]` y XOR en `st_mtime_ns` reemplazada por `hash` de tupla completa.
- Refutados: 0
- Corrección: pasada única aplicada en `telemetry.py`, `pty_terminal.py`, `app.py`, `widgets.py`, `styles.tcss` + tests de regresión · gates repetidos: `python -m dass_aos verify` (`ruff check .` + 179 tests OK), `aos scan --dry-run` (OK), `aos doctor` (0 err · 0 warn) → verde
- Pendientes: 0
- Documentos corregidos: `.aos/specs/003-tui-v2-lazy-loading-workflows-alertas-pending-control-de-sesiones-y-voz.prd.md`, `.aos/specs/003-tui-v2-lazy-loading-workflows-alertas-pending-control-de-sesiones-y-voz.trd.md`, `.aos/knowledge/lessons/LEDGER.md`

## Registro de Bloqueos
- Ninguno.
