---
id: 202612112023
type: plan
status: done
priority: high
tags: [plan/refactor, harness, tokens]
created: 2026-12-11
---

# Plan: Harness lean por evidencia

> Objetivo (Definition of Done): `CA-1`..`CA-7` de `.aos/specs/004-harness-lean-por-evidencia.prd.md`, con las salvaguardas intactas y la medición de cierre menor o igual que la línea base.

## Contexto
- PRD: `.aos/specs/004-harness-lean-por-evidencia.prd.md` · TRD: `.aos/specs/004-harness-lean-por-evidencia.trd.md`
- Fuente: https://claude.dev/blog/unhobbling-agent-harnesses/
- Riesgo: contratos compartidos (plantillas de las dos herramientas, `harness_profile`, frontmatter de roles) → tier medio.

## Fases
- [x] Fase 0: Gates en verde + línea base (`CA-1`, `CA-2`)
  - Causa de los 3 fallos: `collect_telemetry` usa `project_root.resolve()` (nombre largo `H P`) y las rutas registradas llegan en 8.3 (`HP12D5~1`). Fix: `_expand_short_path` en `_normalize_path_str` y `_relativize_project_path` (`dass_aos/telemetry.py`). `tests.test_telemetry` 21/21 OK; `aos verify` verde.
  - Arreglar los 3 fallos de `tests/test_telemetry.py` (ya fallaban en `83d58c7`).
  - Anotar aquí: tokens always-on por archivo (`aos doctor`), bytes de `pre-task.md`/`phased-delivery.md`, nº de `.claude/agents/`, duración de `aos verify`.
  - Gate: `aos verify` en verde.
- [x] Fase 1: Delegación opcional (`CA-3`, `CA-4` parcial)
  - `Role.delegable` (`native/sources.py`) + filtro en `native/claude.py`; `delegable: true` en `reviewer`, `adversarial-verifier`, `security-auditor` (solo lectura = límite). Tests RED→GREEN: `test_only_delegable_roles_become_subagents`, `test_role_losing_delegable_is_pruned_on_regenerate`. `.claude/agents/`: 7 → 3 (los 4 restantes se podan y salen del `.gitignore` gestionado).
  - `phased-delivery` §3–§4: sin "rol X" ni "un agente por fase"; inline por defecto y delegación por contexto separable. `aos verify` verde.
  - `delegable` en el frontmatter de los roles; `native/claude.py` publica solo los delegables.
  - `phased-delivery` §4: delegar por contexto separable, sin "un agente por fase".
  - Gate: tests de native + `aos verify`.
- [x] Fase 2: Pre-task/post-task/bloque lean + perfil por herramienta (`CA-4`, `CA-6`)
  - `resolve_harness_profile(root, target_file)` admite `{herramienta|"default": perfil}` y valida claves y valores (`sync.py`). `LEAN_LIFECYCLE` para `minimal`: objetivo, porqué y cuándo, sin "Obligatorio" ni "verifica antes de cerrar". Tests RED→GREEN: `test_harness_profile_per_tool_object`, `test_minimal_block_states_goal_and_why_without_boosters`.
  - Hooks: pre-task de 11 a 8 puntos condicionales (fuera "confirmar refresh", "asumir rol" y "comprobar estado real"; línea base solo si hay código con tests). Session-start sin "declarar preparación". Post-task con el objetivo en lugar de "Obligatorio".
  - Config del repo: `claude-code: minimal`, `antigravity: standard`. `CLAUDE.md` lean y `GEMINI.md`/`AGENTS.md` con ciclo explícito. `aos verify` verde.
  - Reescribir hooks como objetivo + porqué + cuándo, sin refuerzos; quitar "asumir rol", "confirmar refresh" y "comprobar estado real"; línea base de tests solo si aplica.
  - `harness_profile` admite objeto por herramienta; `.aos/config.json` de este repo: `claude-code: minimal`, `antigravity: standard`.
  - Gate: tests de sync + `aos sync` + `aos verify`.
- [x] Fase 3: Señales de recursos en `refresh` (`CA-7`)
  - `memory.resources_line(root, tool)`: hora con offset, más en Claude las ventanas 5h/7d (`rate_limits`) y los tokens de las sesiones del proyecto de las últimas 24 h (`_parse_claude_tokens`, ~0,02 s). En agy solo la hora. Cada fuente se omite si falla. Va en el refresh completo y en `--brief`; el hook de agy pasa `tool="antigravity"`. Tests RED→GREEN: 3 en `test_memory`.
  - En vivo: `aos refresh` → `hora 2026-12-11 20:39 -0500 · tokens proyecto 24h 214.5k`. Hook agy → `hora …` en 413 ms. `aos verify` verde.
  - Bloqueo externo: sin `statusLine` → `aos statusline` en `~/.claude/settings.json` (ajuste de usuario) no hay datos 5h/7d, y en la extensión de VS Code no corre.
  - Gate: tests de memory + `aos refresh` real.
- [x] Fase 4: Lint de anti-patrones en `aos doctor` (`CA-5`)
  - `check_harness_antipatterns` (`doctor.py`): refuerzos, delegación obligatoria, rituales de verificación y razonamiento guionizado en hooks, roles, skills y en los archivos de instrucciones con perfil `minimal`; excepción con `aos-lint: ok`. Tests: `TestHarnessAntipatterns` (3). `aos doctor`: 0 errores · 0 avisos.
  - Gate: tests de doctor + `aos doctor` sin avisos sobre las plantillas propias.
- [x] Fase 5: Cierre
  - `adversarial-review` (1 lente, corrección; candidato `e2f14dc4`): APROBADO con 3 hallazgos confirmados y corregidos de una vez: (1) los tokens de 24 h omitían subagentes y contaban la sesión completa → incluir `subagents/*.jsonl` y etiqueta honesta "tokens sesiones activas 24h"; (2) un valor no hashable en `harness_profile` daba `TypeError` → `ValueError`; (3) `antigravity` y `gemini-cli` comparten `GEMINI.md` y el orden decidía en silencio → `ValueError` si discrepan. Tests de regresión en `test_sync`/`test_memory`.
  - Gates: `aos verify` verde, `aos doctor` 0/0, `aos scan --dry-run` sin fallos. `live-verify` CLI: `aos refresh --brief` → `hora 2026-12-11 20:51 -0500 · tokens sesiones activas 24h 414.6k`.
  - `CA-2` parcial: pre-task y subagentes bajan; `CLAUDE.md` igual (~818 tok), y post-task, `phased-delivery` y la salida de refresh suben 48–83 B. Ver LEDGER 2026-12-11.
  - Medición de cierre frente a la línea base, `live-verify` del CLI, `adversarial-review` con 1 lente, `aos scan --dry-run`, LEDGER y archivar el plan.

## Línea base (Fase 0, 2026-12-11)
| Métrica | Base | Cierre |
|---|---|---|
| `CLAUDE.md` always-on (`aos doctor`) | ~818 tok (managed ~763) | ~818 tok (3273 vs 3275 chars): el porqué ocupa lo que ahorran los pasos quitados |
| `GEMINI.md` always-on | ~1022 tok (managed ~967) | ~1022 tok (perfil `standard`, sin cambios a propósito) |
| `.aos/hooks/pre-task.md` | 2498 B (11 pasos "Obligatorio") | 2148 B (8 condicionales) ✓ |
| `.aos/hooks/post-task.md` | 2650 B | 2700 B (+50: el objetivo sustituye a "Obligatorio") ✗ |
| `phased-delivery.md` | 9449 B | 9532 B (+83: criterio de delegación) ✗ |
| Subagentes en `.claude/agents/` | 7 | 3 ✓ |
| Salida `aos refresh` | 5584 B | 5632 B (+48: línea `Recursos`, CA-7) ✗ |
| `aos verify` (lint + 192 tests) | 144 s | 132 s (+8 tests). La línea base pre-task ya solo corre si hay código con tests ✓ |

## Discovery Trail / Bloqueos
- 2026-12-11: el punto "revisión solo al final" ya se cumple (`phased-delivery` §5 son gates deterministas y §7 revisa una vez). Sin cambios.
