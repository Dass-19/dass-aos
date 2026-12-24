---
id: 202612241053
type: plan
status: active
priority: high
tags: [plan/feature, performance, tui, testing, live-verify, harness]
created: 2026-12-24
branch: dev
prd: .aos/specs/004-harness-lean-por-evidencia.prd.md
trd: .aos/specs/004-harness-lean-por-evidencia.trd.md
---

# Plan: Feature — Optimización TUI, Testing Aislado (AAA/F.I.R.S.T.), Live-Verify Exhaustivo y Harness Agnóstico

> Objetivo (Definition of Done):
> 1. `collect_telemetry(include_slow=True, include_tokens=True)` elimina llamadas redundantes a `get_available_skills()` y `native_source_hash()` dentro de `doctor.collect_findings()`, reduciendo ≥35 % el tiempo del refresh lento en frío respecto a la línea base (800–966 ms), e incorpora `orjson` como dependencia opcional con fallback transparente a stdlib `json` (respaldado por `ADR-012`).
> 2. `aos verify` soporta ejecución aislada por fase (`--tests` / `--changed`, agnóstico al stack) y las plantillas de `phased-delivery`, `qa-tester`, `pre-task`, `post-task` y `plans/templates/feature.md` formalizan AAA + F.I.R.S.T., gates aislados por fase y suite completa únicamente al cierre.
> 3. `live-verify.md` exige matriz de escenarios (contrato API, campos/validaciones, lógica de negocio, persistencia y anti-mock) y `run_smoke_test.py` procesa `--contract_path` (stdlib pura) ejecutando casos declarativos reales más allá de `/health`.
> 4. `protected_paths` (aviso por defecto, bloqueo opt-in), guía de `REVIEW.md`/tope de observaciones menores en `adversarial-review.md`, vertical slices en `phased-delivery.md` y contrato opcional de hook `on-stop` (≤3 reintentos) quedan integrados y sincronizados vía `aos sync`.
> 5. Al cierre, suite completa (`aos verify`), `aos scan --dry-run`, `live-verify` CLI real, `adversarial-review` **4R** con recibo y `aos doctor` terminan en verde.

## Contexto y Archivos Afectados
- Rama de trabajo: `dev` (creada desde `main` en `692e0e6`).
- Base relacionada: PRD/TRD `.aos/specs/004-harness-lean-por-evidencia.{prd,trd}.md` (no se duplica trabajo ya entregado en `9657cd5`: `harness_profile`, `delegable`, lint de antipatrones en `aos doctor`, `Recursos` en `aos refresh`, `pre-commit` lint-only).
- Archivos previstos:
  - **Fase 1 (TUI + `orjson`):**
    - `.aos/decisions/ADR-012-orjson-opcional-y-cache-doctor.md` (nuevo)
    - `pyproject.toml` (extra opcional `orjson>=3.9` bajo `[tui]` y/o `[fast]`, manteniendo core sin deps obligatorias)
    - `dass_aos/sync.py` (opcional: helper con caché por invocación o parámetro `available_skills`)
    - `dass_aos/native/manifest.py` (permitir reutilizar `source_hash` precomputado en una misma pasada)
    - `dass_aos/doctor.py` (deduplicar `get_available_skills()` y `native_source_hash()` dentro de `collect_findings()`)
    - `dass_aos/telemetry.py` (helper `_json_loads()` con `orjson` opcional + fallback stdlib `json` en los 18 puntos `json.loads`)
    - `dass_aos/tui/app.py` (revisar imports diferidos opcionales / disparo de `force_slow=True` tras primer pintado)
    - `tests/test_doctor.py`, `tests/test_telemetry.py`, `tests/test_sync.py` (tests AAA aislados)
  - **Fase 2 (Testing aislado por fase + AAA/F.I.R.S.T.):**
    - `dass_aos/verifier.py` (soporte `--tests` / `--changed` agnóstico por stack: Python unittest/pytest, Node npm/vitest/jest, Go, Rust)
    - `dass_aos/cli.py` (flags `--tests` y `--changed` en subcomando `verify`)
    - `dass_aos/templates/skills/specs/phased-delivery.md` (vertical slices, gates aislados por fase, suite completa al cierre, guía de tests difíciles de engañar: E2E/property/differential)
    - `dass_aos/templates/agents/qa-tester.md` (estándar AAA + F.I.R.S.T. y separación unit vs integración/aceptación)
    - `dass_aos/templates/plans/templates/feature.md` (plantilla de fases con `Gate:` aislado + cierre con suite completa)
    - `dass_aos/templates/hooks/pre-task.md` (línea base selectiva por área en tareas no transversales)
    - `dass_aos/templates/hooks/post-task.md` (aclarar suite completa al cierre tras fases aisladas)
    - `tests/test_verifier.py` (nuevo, AAA + F.I.R.S.T.) y `tests/test_plans.py`
  - **Fase 3 (`live-verify` + `api-smoke-test`):**
    - `dass_aos/templates/skills/specs/live-verify.md` (matriz obligatoria: contrato API, campos/payloads, lógica de negocio, persistencia, anti-mock)
    - `dass_aos/templates/skills/specs/api-smoke-test.md` (documentar nuevo formato de contrato/escenarios)
    - `dass_aos/templates/skills/bin/run_smoke_test.py` (stdlib pura: parsear `--contract_path` JSON/subset YAML y ejecutar casos `happy`, `validation_error`, `not_found`, `unauthorized` con aserciones de `status`, `required_fields`, `field_types`, `read_after_write`)
    - `tests/test_smoke_test.py` (nuevo, AAA + servidor HTTP efímero en memoria `http.server`)
  - **Fase 4 (Harness agnóstico: `protected_paths`, `REVIEW.md`, `on-stop`):**
    - `dass_aos/constants.py` (`DEFAULT_PROTECTED_PATHS` y `DEFAULT_PROTECTED_PATHS_MODE = "warn"`)
    - `dass_aos/templates/hooks/pre_commit.py` (comprobar `protected_paths`: `warn` por defecto, `block` solo si `protected_paths_mode == "block"`)
    - `dass_aos/doctor.py` (reportar estado/aviso de `protected_paths` si procede)
    - `dass_aos/templates/skills/specs/adversarial-review.md` (sección opcional `REVIEW.md` / `.local.md`: definición de fallo crítico, rutas excluidas, tope de observaciones menores y verificación de cambios en `protected_paths`)
    - `dass_aos/templates/skills/specs/memory-refresh.md` (nota breve de higiene de contexto: *rewind > correct*, *compact con foco*, sesión nueva por tarea)
    - `dass_aos/native/claude.py` (solo si aplica: soporte opt-in de hook `Stop` con cap de 3 reintentos vía `aos verify --compact --changed`, sin alterar comportamiento por defecto)
    - `tests/test_pre_commit.py`, `tests/test_doctor.py`, `tests/test_native_tools.py`
- ADRs vinculados: `ADR-003` (plantillas del paquete + `.local.md`), `ADR-006` (flujo de entrega en el motor), `ADR-008` (riesgo y revisión con recibo), `ADR-010` (TUI opcional y core sin deps), `ADR-012` (por crear en Fase 1: `orjson` opcional y caché por pasada).
- Gotchas a considerar:
  - `.aos/knowledge/gotchas/templates-fuera-del-paquete.md`: editar siempre `dass_aos/templates/...` y propagar a `.aos/` con `aos sync`.
  - `.aos/knowledge/gotchas/windows-cp1252-encoding.md`: salidas UTF-8 seguras en `verifier.py` y `run_smoke_test.py`.
- Contratos a crear/actualizar: ninguno en `.aos/contracts/` (interfaz CLI `aos verify` compatible hacia atrás; nuevos flags son opcionales).
- Riesgo (ADR-008): **Alto — Tier 4R**. Motivos: modifica hooks de git (`pre_commit.py`), motor de verificación (`verifier.py`), plantillas compartidas del motor (`dass_aos/templates/`) y añade una dependencia opcional (`orjson`).

### Línea Base Medida (2026-12-24, `dev` @ `692e0e6`, Python 3.10, Windows)
- `import textual` + `textual.app/widgets`: `683 ms` (`405 + 278 ms`)
- `import dass_aos.tui.app`: `321 ms`
- `import dass_aos.telemetry`: `184 ms`
- `collect_telemetry(include_slow=False, include_tokens=False)`: `59 ms`
- `collect_telemetry(include_slow=True, include_tokens=True)`: `800–966 ms` (1ª llamada), `492 ms` (2ª llamada)
- `doctor.collect_findings()`: `427 ms` (53 % del total)
  - `sync.get_available_skills()` llamado `7×` → `_glob_matches_pruned()` llamado `344×` = `402 ms`
  - `native_source_hash()` llamado `4×` = `234 ms`
- `orjson` en entorno actual: instalado (`3.13.0`).
- `run_smoke_test.py`: 30 líneas; ignora `--contract_path` y solo consulta `GET /health`.

## Fases de Ejecución Atómica
> Cada fase intermedia ejecuta **únicamente gates aislados** (lint de archivos tocados + tests de esa fase). La **suite completa** se ejecuta solo en la Fase 5 (cierre) junto con `live-verify` y `adversarial-review` 4R. Todos los tests nuevos siguen **AAA** (*Arrange / Act / Assert*) y **F.I.R.S.T.** (*Fast, Isolated, Repeatable, Self-validating, Timely*).

- [x] **Fase 1: Rendimiento TUI (caché stdlib + `orjson` opcional)**
  - Escribir `.aos/decisions/ADR-012-orjson-opcional-y-cache-doctor.md` documentando `orjson>=3.9` como extra opcional (core sigue 100 % stdlib per `ADR-010`) y estrategia de caché por pasada en `doctor.collect_findings()`.
  - Añadir `orjson>=3.9` como extra opcional en `pyproject.toml` (p. ej. dentro de `tui` y/o extra `fast`, respetando compatibilidad Python >=3.8).
  - Deduplicar `get_available_skills()` y `native_source_hash()` dentro de una única pasada de `doctor.collect_findings()` (pasando caché/valores precomputados sin estado global mutable obsoleto).
  - En `dass_aos/telemetry.py`, crear helper `_json_loads(data: str | bytes)` que use `orjson.loads` si está disponible y caiga limpiamente a `json.loads` (preservando comportamiento con `utf-8` / `errors="replace"` y `ValueError`/`JSONDecodeError`). Reemplazar los 18 usos en `telemetry.py`.
  - Evaluar y aplicar ajuste mínimo en `dass_aos/tui/app.py` si el primer `force_slow=True` compite con el primer pintado.
  - Tests AAA (RED → GREEN):
    - `test_doctor.py`: comprobar que `collect_findings()` invoca `get_available_skills` y `native_source_hash` como máximo 1 vez por pasada y produce exactamente los mismos hallazgos.
    - `test_telemetry.py`: comprobar paridad de `_json_loads` con `orjson` y con fallback `json` (incluyendo bytes inválidos y strings UTF-8).
  - Gate: `ruff check dass_aos/doctor.py dass_aos/sync.py dass_aos/native/manifest.py dass_aos/telemetry.py dass_aos/tui/app.py tests/test_doctor.py tests/test_telemetry.py tests/test_sync.py` + `python -m unittest tests/test_doctor.py tests/test_sync.py tests/test_telemetry.py` + micro-benchmark `collect_telemetry(include_slow=True, include_tokens=True)` con mejora ≥35 % vs 800 ms.
  - Evidencia (2026-12-24): RED visto (`skill_spy.call_count == 6 != 1`, `AttributeError: _json_loads`) → GREEN. `ruff check`: `All checks passed!`. `56 tests`: `OK` (28.149 s). Benchmark: `1st full: 800–966 ms → 460.4 ms` (−42 % a −52 %), `2nd full: 492 ms → 220.9 ms` (−55 %), `fast only: 64.2 ms`. `ADR-012` creado. `tui/app.py` no requirió cambios tras el recorte en `doctor.py`.

- [x] **Fase 2: Testing Aislado por Fase (`aos verify`) + AAA / F.I.R.S.T.**
  - En `dass_aos/verifier.py`: añadir parámetros `tests: Optional[str] = None` y `changed_only: bool = False` (sin romper la llamada actual sin flags).
    - Con `--tests "<rutas/patron>"`: construir comando aislado según stack detectado (`unittest`, `pytest`, `npm/vitest/jest`, `go test`, `cargo test`) o ejecutar comando explícito si ya es un comando de test.
    - Con `--changed`: resolver archivos cambiados vía git (`diff HEAD` + untracked, reutilizando helper de `risk.py`) y seleccionar solo tests relacionados existentes (si no hay tests mapeables, informar `SKIPPED` claro en lugar de correr toda la suite ni dar falso verde silencioso).
  - En `dass_aos/cli.py`: exponer `--tests` y `--changed` en `aos verify`.
  - Actualizar plantillas en `dass_aos/templates/`:
    - `skills/specs/phased-delivery.md`: vertical slices por defecto en alcance de producto, gates aislados por fase (`aos verify --tests ...` / `--changed`), suite completa solo en cierre, y tabla breve de tests difíciles de engañar (E2E/flujo real, property-based, differential).
    - `agents/qa-tester.md`: estándar AAA (*Arrange-Act-Assert*) + principios F.I.R.S.T. + separación unit vs integración/aceptación.
    - `plans/templates/feature.md`: gates aislados en fases intermedias; suite completa + `live-verify` + `adversarial-review` en fase de cierre.
    - `hooks/pre-task.md`: línea base selectiva del área afectada cuando la tarea no es transversal.
    - `hooks/post-task.md`: distinguir check rápido de fase vs suite completa de cierre.
  - Tests AAA (RED → GREEN): `tests/test_verifier.py` (ejecución aislada `--tests`, mapeo `--changed` con hit y sin hit, fallback sin comando, preservación de modo completo sin flags, código de salida) y `tests/test_plans.py`.
  - Gate: `ruff check dass_aos/verifier.py dass_aos/cli.py tests/test_verifier.py tests/test_plans.py` + `python -m unittest tests/test_verifier.py tests/test_plans.py`.
  - Evidencia (2026-12-24): RED visto (`ImportError: build_scoped_test_command`, `AssertionError: '--tests' not found`) → GREEN. `ruff check`: `All checks passed!`. `10 tests`: `OK` (1.222 s).

- [x] **Fase 3: `live-verify` Exhaustivo y `api-smoke-test` Real**
  - Actualizar `dass_aos/templates/skills/specs/live-verify.md`:
    - Incorporar matriz obligatoria por flujo/endpoint tocado (en entorno desechable, sin mocks de lógica bajo prueba):
      1. **Contrato API**: status HTTP, headers clave (`Content-Type`, auth/cookies sin exponer valores), esquema, tipos, requeridos vs opcionales.
      2. **Campos y validación**: payload completo, solo requeridos, vacíos/`null`/tipo inválido, límites (min/max/longitud/UTF-8), duplicados e idempotencia.
      3. **Lógica de negocio**: transiciones válidas e inválidas (`404`, `409`, `401`/`403`), efectos persistidos (*read-after-write*) y aislamiento por rol/usuario si aplica.
      4. **Trazabilidad**: todo escenario no ejercitable pasa explícitamente a "no ejercido / prueba manual".
  - Evolucionar `dass_aos/templates/skills/bin/run_smoke_test.py` (stdlib pura, cero deps nuevas):
    - Mantener compatibilidad con `--base_url` sin `--contract_path` (`/health`).
    - Con `--contract_path`: soportar archivo de escenarios JSON (y subset YAML plano / lista de checks) con casos `happy`, `validation_error`, `not_found`, `unauthorized`, validando `status`, `headers` esperados, `required_fields`, `field_types` y verificación opcional `read_after_write` (sin imprimir secretos/tokens).
    - Salida JSON estructurada con resumen `passed / failed / skipped` y exit code ≠ 0 ante cualquier fallo.
  - Actualizar `dass_aos/templates/skills/specs/api-smoke-test.md` documentando el esquema de escenarios y ejemplo mínimo.
  - Tests AAA (RED → GREEN): `tests/test_smoke_test.py` levantando `http.server` desechable en puerto efímero (`0`) para probar: `/health` legacy, caso `happy` con validación de tipos/campos, `validation_error` (422/400), `not_found` (404), `read_after_write`, fallo por campo faltante/tipo incorrecto, redacción de headers sensibles y JSON inválido.
  - Gate: `ruff check dass_aos/templates/skills/bin/run_smoke_test.py tests/test_smoke_test.py` + `python -m unittest tests/test_smoke_test.py`.
  - Evidencia (2026-12-24): RED visto (`4 errors: AttributeError: run_suite`) → GREEN. `ruff check`: `All checks passed!`. `4 tests`: `OK` (0.649 s).

- [x] **Fase 4: Mejoras Agnósticas del Harness (`protected_paths`, `REVIEW.md`, `on-stop` opt-in)**
  - `dass_aos/constants.py`: añadir `DEFAULT_PROTECTED_PATHS` (tests de aceptación, `.aos/contracts/`, `.aos/hooks/`, scripts de gate) y modo por defecto `"warn"`.
  - `dass_aos/templates/hooks/pre_commit.py`: leer `protected_paths` y `protected_paths_mode` (`"warn"` por defecto, `"block"` opt-in). En `warn`, listar rutas tocadas en stderr y permitir continuar; en `block`, devolver código 1 con mensaje claro. Mantener `deny_paths` (secretos) bloqueando siempre como hoy.
  - `dass_aos/doctor.py`: reportar aviso si `protected_paths_mode` es inválido o si existe `.aos/knowledge/frictions.md` con entradas pendientes (solo lectura).
  - `dass_aos/templates/skills/specs/adversarial-review.md`: añadir sección breve sobre `adversarial-review.local.md` (qué significa *fallo crítico* en el proyecto, rutas excluidas ya cubiertas por CI/generados, tope de observaciones menores y revisión explícita si hubo cambios en `protected_paths`).
  - `dass_aos/templates/skills/specs/memory-refresh.md`: nota breve de higiene de contexto (*rewind > correct*, *compact con foco*, sesión nueva por tarea).
  - `dass_aos/native/claude.py`: documentar / soportar opt-in (`"stop_gate": true` en `.aos/config.json`) para hook `Stop` con `aos verify --compact --changed` y tope de 3 reintentos (código de salida `2` con stderr en fallo). Desactivado por defecto para no imponer overhead no pedido.
  - Tests AAA (RED → GREEN): `tests/test_pre_commit.py` (`protected_paths` en modo `warn` vs `block`, sin interferir con `deny_paths`), `tests/test_doctor.py` y `tests/test_native_tools.py` (hook `Stop` solo cuando `stop_gate: true`).
  - Gate: `ruff check dass_aos/constants.py dass_aos/templates/hooks/pre_commit.py dass_aos/doctor.py dass_aos/native/claude.py tests/test_pre_commit.py tests/test_doctor.py tests/test_native_tools.py` + `python -m unittest tests/test_pre_commit.py tests/test_doctor.py tests/test_native_tools.py`.
  - Evidencia (2026-12-24): RED visto (`ImportError: stop_gate_hook`, `protected_paths` ausente en stderr y doctor) → GREEN. `ruff check`: `All checks passed!`. `45 tests`: `OK` (17.669 s). `test_shipped_templates_are_clean`: OK (0 antipatterns nuevos).

- [x] **Fase 5: Cierre — Suite Completa, Verificación en Vivo y Revisión 4R**
  - Ejecutar `aos sync` para propagar plantillas de `dass_aos/templates/` a `.aos/` y `CLAUDE.md` / `GEMINI.md` / `AGENTS.md` (y verificar copia de `.aos/hooks/pre_commit.py`).
  - Ejecutar **suite completa** `aos verify` y `aos scan --dry-run`.
  - Ejecutar `live-verify` vía CLI real en directorio temporal:
    - `aos verify --tests tests/test_risk.py` y `aos verify --changed`
    - `run_smoke_test.py` contra servidor temporal con casos válidos e inválidos
    - `pre_commit.py` con archivo en `protected_paths` en modo `warn` y modo `block`
    - `aos doctor` (0 errores, revisar 0 avisos nuevos de antipatrones en plantillas)
  - Congelar candidato (`git stash create` + `git status --porcelain`) y ejecutar `adversarial-review` **Tier 4R** (Risk, Resilience, Readability, Reliability) + `adversarial-verifier` por hallazgo → una sola corrección acotada si hay confirmados → repetir gates afectados + acuse final en este plan.
  - Actualizar `.aos/knowledge/lessons/LEDGER.md` con evidencia real (benchmark antes/después de `collect_telemetry` y resultado del plan).
  - Mover el plan a `.aos/plans/archive/` cuando todo esté en verde. (Commit solo si el usuario lo pide.)
  - Gate: `aos verify` completo (exit 0) + `aos scan --dry-run` (exit 0) + `aos doctor` (0 errores, 0 avisos nuevos en plantillas) + recibo 4R con acuse cerrado.
  - Evidencia (2026-12-24): `aos sync` + `adapt-native antigravity/claude-code --yes` aplicados. Suite completa `aos verify --compact`: PASSED (1m41s). `aos scan --dry-run`: exit 0. `live-verify` CLI: `aos verify --tests tests/test_risk.py --compact` PASSED, `run_smoke_test.py` 2/2 passed (exit 0). `aos doctor`: `0 errores · 0 avisos · 6 info` (`CLAUDE.md` bloque managed `~763 tok`). Post-fix 4R: `ruff check dass_aos tests` All checks passed, 102/102 tests afectados (`38/38` en re-run final de `test_pre_commit`, `test_verifier`, `test_telemetry`) en verde.

## Recibo de Revisión (RDD)
- Candidato: `8d8465b1a932f7827489a4a12bed14a7a2a01e49` (base `HEAD`: `692e0e6`) · 36 rastreados + 4 nuevos · 2026-12-24
- Archivos: `pyproject.toml`, `dass_aos/{cli,constants,doctor,sync,telemetry,verifier}.py`, `dass_aos/native/{claude,manifest}.py`, `dass_aos/templates/{agents/qa-tester.md,hooks/pre-task.md,hooks/post-task.md,hooks/pre_commit.py,plans/templates/feature.md,skills/bin/run_smoke_test.py,skills/specs/{adversarial-review,api-smoke-test,live-verify,memory-refresh,phased-delivery}.md}`, `.aos/decisions/ADR-012-orjson-opcional-y-cache-doctor.md`, `tests/test_{doctor,native_tools,plans,pre_commit,smoke_test,telemetry,verifier}.py` (más espejos en `.aos/` y `CLAUDE.md` tras `aos sync`).
- Tier: alto (riesgo nombrado: hooks de git, motor de verificación, plantillas compartidas del motor y dependencia opcional `orjson`).
- Lentes: 4R (`Risk + Resilience` y `Readability + Reliability`) + 3 verificadores adversariales independientes (`aos-adversarial-verifier`, solo lectura).

### Acuse
- Candidato revisado: `8d8465b1a932f7827489a4a12bed14a7a2a01e49` · tier alto · lentes 4R
- Confirmados y corregidos (1 pasada acotada):
  - `dass_aos/native/claude.py`: `stop_gate_hook` redirige `stdout` de `run_verification` a `stderr` antes de exit `2`, valida `isinstance(payload, dict)`, usa `CLAUDE_PROJECT_DIR` + fallback `python/py/python3`, y limpia `hooks.Stop` al pasar `stop_gate` de `true` a `false`.
  - `dass_aos/native/manifest.py`: `native_source_hash` incluye los flags efectivos `stop_gate` y `rtk` de `config.json`.
  - `dass_aos/verifier.py`: `build_scoped_test_argv` sin re-split de comillas, `_split_tokens` quita comillas envolventes en Windows, `_unittest_target` limpia prefijo `./`, ejecución scoped con `shell=False`, `encoding="utf-8", errors="replace"` en `compact`, `utf-8-sig` en `load_project_config`, `go test` mapea `*_test.go` a paquete y `--strict` falla si no hay `test_command`.
  - `dass_aos/templates/skills/bin/run_smoke_test.py`: URL-encoding con `urllib.parse.quote(str(item_id), safe="")`, `_json_equal` estricto (`bool` ≠ `int`), validación de `expect_status` (rechaza `[]` y strings), y redacción también del valor esperado en cabeceras sensibles.
  - `dass_aos/telemetry.py`: `_json_loads` aplica fallback a `json.loads` también para `str` (cubre `NaN`/`Infinity`).
  - `dass_aos/doctor.py`: normaliza `protected_paths_mode` con `.strip().lower()`, valida `isinstance(deny_paths, list)` y deduplica archivos en `check_always_on_budget`.
  - `dass_aos/templates/hooks/pre_commit.py`: `git -c core.quotepath=false diff --cached --name-only -z` en UTF-8 y `os.path.normcase(...).replace("\\", "/")` en `matches`.
  - Tests de regresión AAA añadidos en `test_native_tools.py`, `test_verifier.py`, `test_smoke_test.py`, `test_telemetry.py`, `test_doctor.py` y `test_pre_commit.py` (incluyendo test real de rama `<redacted>`).
- Refutados: 1 (`verifier.py --strict --changed` cuando sí existe `test_command` y simplemente no hay tests relacionados: debe ser `SKIPPED`/exit 0).
- Corrección: 1 pasada acotada (+ 3 ajustes de Windows/orjson tras re-ejecutar tests: `normcase` con `/`, stripping de comillas `shlex` `posix=False`, paridad `int64` con `orjson`) · gates repetidos: `ruff check dass_aos tests` → `All checks passed!`, `test_pre_commit` + `test_verifier` + `test_telemetry` → `38 tests OK`, `aos doctor` → `0 errores · 0 avisos · 6 info`.
- Pendientes: 0 (ambos preexistentes resueltos el 2026-12-24: `dass_aos/doctor.py:check_contracts` captura `(OSError, UnicodeDecodeError)` y usa `utf-8-sig` para `.json`, y `tests/test_telemetry.py:test_rtk_gain_parser_handles_output_timeout_malformed_and_absent` aísla `_RTK_GAIN_CACHE` con `mock.patch.object`).
- Documentos actualizados: `ADR-012-orjson-opcional-y-cache-doctor.md`, `.aos/knowledge/lessons/LEDGER.md`, espejos `.aos/` y manifests nativos.

## Registro de Preguntas y Decisiones (Discovery Trail)
- **Pregunta 1:** En `protected_paths`, ¿`pre-commit` debe bloquear cambios por defecto o emitir solo aviso (bloqueo opt-in)?
  - **Opciones:** (a) Aviso por defecto, bloqueo opt-in (recomendada); (b) Bloqueo por defecto.
  - **Decisión:** Aviso por defecto (`protected_paths_mode: "warn"`), bloqueo opt-in (`"block"`). `deny_paths` (secretos) se mantiene bloqueando siempre.
  - **Fecha:** 2026-12-24
- **Pregunta 2:** Estrategia de rendimiento para la TUI (`stdlib` vs dependencias externas).
  - **Opciones:** (a) Solo optimización stdlib en `doctor.collect_findings()`; (b) Optimización stdlib + añadir `orjson` opcional.
  - **Decisión:** Optimización stdlib (deduplicar `get_available_skills()` y `native_source_hash()` en `doctor.collect_findings()`) **y** agregar `orjson` como dependencia opcional con fallback a stdlib `json` (formalizado en `ADR-012` para respetar `ADR-010`).
  - **Fecha:** 2026-12-24

## Registro de Bloqueos
- (ninguno)
