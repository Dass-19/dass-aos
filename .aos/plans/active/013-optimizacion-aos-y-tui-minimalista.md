# Feature: Optimización de Tokens, Rapidez, Fluidez y TUI Minimalista

## Contexto y Objetivos
- Reducir el consumo de tokens always-on (`build_managed_block`, roles caveman, auditoría en `doctor.py`).
- Hacer el RAG (`rag.py`) y `aos refresh` más rápidos, precisos y acotados en tokens (`--fast`, `--max-tokens`, stopwords, dedup, boost por kind).
- Acelerar telemetría (`ThreadPoolExecutor`), `aos verify --compact` y `aos scan --changed`.
- Añadir enrutado automático por riesgo (`dass_aos/risk.py`, `aos risk`) y validación ligera de contratos.
- Rediseñar la TUI (`dass_aos/tui/`) hacia un layout más minimalista, compacto y responsive manteniendo el DNA visual.

## Fase 1 — Ahorro de Tokens Always-On y Handoffs
- [x] Compactar `build_managed_block()` en `dass_aos/sync.py` (soporte `harness_profile: standard|minimal`, omitir duplicación con `adapt-native`, regla anti-re-ejecución RTK, preservar Ciclo de Vida + Ponytail + Evidencia).
- [x] Mejorar auditoría always-on en `dass_aos/doctor.py` (reporte INFO siempre de tokens always-on, umbral WARN 8k, aviso de skills pesadas >8 KB).
- [x] Añadir formato de retorno caveman fijo en los 7 roles (`dass_aos/templates/agents/*.md`) y sincronizar con `aos sync`.
- [x] Gate: `unittest` + `ruff check .` + medir reducción de `CLAUDE.md`/`GEMINI.md`/`AGENTS.md`.

## Fase 2 — RAG Preciso, Rápido y Refresh Inteligente
- [x] Lazy-load de `FastEmbedProvider` y modo `--fast` / `rag_mode` en `dass_aos/rag.py`.
- [x] Filtrar stopwords ES/EN en `_fts_query()`, mover `exclude_kinds` al `WHERE` SQL, mejorar `_metadata_factor()` por `kind`, dedup por `doc_path` y umbral mínimo relativo.
- [x] Añadir `--max-tokens N` en `aos context` y limpiar ruido de formato; usar `fast=True` y `--max-tokens 300` en `aos refresh`.
- [x] Compactar `run_memory_refresh()` en `dass_aos/memory.py` (truncar evidencia de lecciones, añadir `--brief`).
- [x] Gate: nuevos tests en `tests/test_rag.py` y `tests/test_memory.py` + `unittest`.

## Fase 3 — Rapidez de Telemetría, Verify Compacto y Scanners Selectivos
- [x] Paralelizar `_collect_git_snapshot`, `_collect_claude_sessions` y `_collect_antigravity_sessions` con `ThreadPoolExecutor` en `dass_aos/telemetry.py`.
- [x] Añadir `--compact` en `dass_aos/verifier.py` y `dass_aos/cli.py`.
- [x] Añadir `--changed` en `dass_aos/scanners.py` y `dass_aos/cli.py` (semgrep/checkov solo sobre archivos modificados).
- [x] Gate: tests + `unittest`.

## Fase 4 — Fluidez: Enrutado Automático por Riesgo y Validación de Contratos
- [x] Crear `dass_aos/risk.py` con `assess_diff_risk()` (tiers `0 / 1 / 4R`, razones y skills sugeridas) y comando `aos risk [--json]`.
- [x] Integrar aviso de riesgo en `aos verify` y validación sintáctica de contratos en `dass_aos/doctor.py`.
- [x] Gate: nuevos tests en `tests/test_risk.py` y `tests/test_doctor.py` + `unittest`.

## Fase 5 — TUI Minimalista: Header Compacto, Resumen y Tab 6 (Tokens)
- [x] Añadir `brand_lockup_compact()` y compactar `#top-bar` (`height: 3`) con proyecto + branch + badge + tooltip de ruta completa + alerta contexto >=80%; conservar `brand_lockup()` grande para retrocompatibilidad.
- [x] Reducir `.kpi-row` a `height: 4` y colapsar `Pulso & Distribución` por defecto (toggle `p`) en Tab 1.
- [x] Ajustar proporciones en Tab 6 (`3fr` desglose / `2fr` sesiones+harness) sin romper selectores de `test_tui.py`.

## Fase 6 — TUI Minimalista: Tab 3 (Agentes), Modo Compacto Global y Responsive
- [x] Compactar columnas de Tab 3 (`28` / `1fr` / `32`), hacer columna derecha colapsable con `]` y ocultar `#agents-graph-box` en modo `-compact`.
- [x] Implementar modo compacto global (`c` / `--compact` / `tui_compact` / `Screen.-compact`) y responsive automático en `on_resize` (`width < 110`, `height < 30`).
- [x] Pulir Tabs 2 (Docs `width: 34`), 4 (Git commits `height: 7`) y 5 (Consola: pills de `height: 1`).
- [x] Gate final: `aos sync`, `aos verify --compact`, `aos scan --changed --dry-run`, `aos doctor`.
