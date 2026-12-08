---
id: 202612040900
type: plan
status: completed
priority: high
tags: [plan/feature, tui, performance, telemetry, pending, claude-code]
created: 2026-12-04
prd: .aos/specs/003-tui-v2-lazy-loading-workflows-alertas-pending-control-de-sesiones-y-voz.prd.md
trd: .aos/specs/003-tui-v2-lazy-loading-workflows-alertas-pending-control-de-sesiones-y-voz.trd.md
---

# Plan: Feature — Optimización de Carga/Render TUI y Detección PENDING en Modo Auto

> Objetivo (Definition of Done): Reducir drásticamente la latencia de arranque en frío (>60s → <3s), polling en caliente (~1.5s → <200ms) y cambio de pestaña en Tab 3 (7.5s → <400ms) sobre proyectos grandes (`ms-project-ube-itb`), y corregir falsos positivos de `PENDING` cuando Claude Code opera en `permissionMode: "auto"` / `"bypassPermissions"` / `"dontAsk"` o ejecuta herramientas de larga duración.

## Contexto y Archivos Afectados
- PRD: `.aos/specs/003-tui-v2-lazy-loading-workflows-alertas-pending-control-de-sesiones-y-voz.prd.md` (`CA-1`, `CA-4`)
- TRD: `.aos/specs/003-tui-v2-lazy-loading-workflows-alertas-pending-control-de-sesiones-y-voz.trd.md`
- Archivos previstos:
  - `dass_aos/telemetry.py`
  - `dass_aos/sync.py`
  - `dass_aos/tui/app.py`
  - `tests/test_telemetry.py`
  - `tests/test_tui.py`
  - `tests/test_sync.py`
- ADRs vinculados: `ADR-008`, `ADR-010`.
- Riesgo (ADR-008): **Medio** (cachés de telemetría por stat/mtime, normalización de rutas Windows, estado de UI y notificaciones `PENDING`) → revisión `adversarial-review` de **1 lente** con recibo.

## Fases de Ejecución Atómica

- [x] Fase 1: Optimización de Telemetría Fría y Polling Caliente (`dass_aos/telemetry.py`, `dass_aos/sync.py`, `tests/test_telemetry.py`)
  - Normalización de rutas en memoria (`os.path.normcase(norm).replace("\\", "/")`) en `_relativize_project_path` y `_normalize_path_str` sin `Path.resolve()` por llamada.
  - Pre-filtro por bytes en `_read_new_jsonl_lines` para Claude (evita `json.loads()` en `api-request-blob`, `file-history-snapshot`, `user` masivos sin `permissionMode`).
  - Caché por `(mtime_ns, size)` de `conversation_summaries.db` + `-wal` en `_antigravity_workspace_conversations` sin cachear errores SQLite transitorios.
  - Caché `_CLAUDE_TASKS_CACHE` para sesiones inactivas/sin cambios y poda de directorios pesados (`node_modules`, `.git`, `.venv`, etc.) en `sync.skill_applies`.
  - Carga diferida de tokens históricos tras el primer pintado (`include_tokens=False` en first paint).
  - Gate: `python -m unittest tests.test_telemetry tests.test_sync -q` → OK + benchmark `ms-project-ube-itb` cold first paint ~2.1–2.7s (desde >60s), `doctor` 923ms (desde 1.98s).

- [x] Fase 2: Detección Precisa de `PENDING` con `permissionMode` (`dass_aos/telemetry.py`, `tests/test_telemetry.py`)
  - Extrae y cachea `permissionMode` desde registros `user` en `_parse_claude_jsonl`, `_update_claude_token_file` y fallback `permissions.defaultMode` en settings.
  - Evalúa todos los `pending_entries` en paralelo: en `auto` / `bypassPermissions` / `dontAsk`, `tool_use` genéricos pasan a `running`; solo `AskUserQuestion`, `ExitPlanMode` o prompts reales en PTY embebido disparan `pending`. En `default`/`acceptEdits`, herramientas de solo lectura (`Read`/`Grep`/`Glob`/etc.) y ediciones permitidas en `acceptEdits` no disparan falso `pending`.
  - Gate: `python -m unittest tests.test_telemetry -k test_claude_permission_mode_auto -v` → OK + verificado en `ms-project-ube-itb` (`b7c77267` pasa de falso `pending` a `running` con `permission_mode='auto'`).

- [x] Fase 3: Aceleración de Renderizado de Tab 3 y Tabs Pesados (`dass_aos/tui/app.py`, `tests/test_tui.py`)
  - `include_tokens=False` en first paint + warmup diferido vía `set_timer(0.05, self._schedule_token_warmup)`.
  - `with self.batch_update():` en `_apply_snapshot` y `_sync_tab`, eliminación del re-render forzado de `tab-agents` cuando no está dirty, y tope de 120 filas en `#agents-tasks-table` modo `Todas`.
  - Gate: benchmark headless en `ms-project-ube-itb` (Tab 3 cached ~891ms bajo contención vs 7.5s previo).

- [x] Fase 4: Verificación Integral, Revisión Adversarial y Cierre
  - Gate: `python -m dass_aos verify`, `python -m dass_aos scan --dry-run`, `python -m dass_aos doctor` en verde + recibo `adversarial-review` (1 lente).

## Recibo de Revisión (RDD)
- Lente: 1 (`aos-reviewer` — subagente `79db1851-ffe1-4463-a4f1-bf3808b8574e`, solo lectura)
- Confirmados y corregidos en una sola pasada acotada: 5
  1. `HIGH` · `dass_aos/telemetry.py:354` — `_normalize_path_str` aplicaba `normcase` después de `replace("\\", "/")`, revirtiendo a `\` en Windows y rompiendo `ws.startswith(root + "/")`. Corregido a `os.path.normcase(norm).replace("\\", "/").rstrip("/")` + test de regresión.
  2. `HIGH` · `dass_aos/tui/app.py:1585,1600` — `_schedule_token_warmup` se llamaba antes de salir del `try:` cuando `self._refreshing` seguía `True`. Corregido con `self.call_from_thread(self.set_timer, 0.05, self._schedule_token_warmup)`.
  3. `MEDIUM` · `dass_aos/telemetry.py:1371,2833` — `tool_use` paralelo `[AskUserQuestion, Grep]` permitía que `Grep` enmascarara el prompt explícito. Corregido evaluando todos los `pending_entries` + test de regresión.
  4. `MEDIUM` · `dass_aos/telemetry.py:2948,2984` — caché de `conversation_summaries.db` ignoraba `-wal` y cacheaba `sqlite3.Error` transitorios. Corregido con `_AGY_WS_CACHE` incluyendo `(mtime_ns, size)` de `-wal` y omitiendo caché en error.
  5. `MEDIUM` · `dass_aos/sync.py:88,104,113` — `_glob_matches_pruned` fallaba en `**/` con 0 directorios intermedios y podaba `.aos` aunque el patrón lo citara. Corregido con `zero_dir_pat` y resta de segmentos explícitos en `ignore_dirs`.
- Refutados: 0 · Pendientes: 0.
