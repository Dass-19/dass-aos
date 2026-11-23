---
id: 202611222231
type: plan
status: active
priority: medium
tags: [plan/feature, tokens, rtk, caveman, ponytail]
created: 2026-11-22
prd:
trd:
---

# Plan: Feature — Optimización de Tokens y Minimalismo (RTK + Caveman + Ponytail)

> Objetivo (Definition of Done): Integrar en DASS-AOS (1) reglas **Ponytail** compactas en el bloque gestionado y roles, (2) protocolo **Caveman** configurable en `.aos/config.json` (estricto entre subagente↔orquestador, conciso/configurable al usuario, excluido en artefactos de `.aos/`), y (3) soporte híbrido opcional para **RTK** en `doctor`/`refresh`, `adapt-native` (Claude Code sin duplicar `rtk init -g` ni alterar comandos `aos`/JSON) y métricas `rtk gain` en `aos tui` (pestaña 7), manteniendo el núcleo *zero-deps* y reduciendo (o sin inflar) el peso *always-on* del bloque gestionado.

## Resumen de Impacto y Trazabilidad
- **Sin PRD/TRD formal**: cambio de mejora operativa del harness con trazabilidad directa en este plan (y propuesta opcional en Fase 5 de crear una plantilla ligera `brief` para futuros cambios de este tipo).
- **Archivos previstos**:
  - `dass_aos/sync.py`, `dass_aos/bootstrap.py`, `dass_aos/constants.py`
  - `dass_aos/templates/agents/*.md` (los 7 roles)
  - `dass_aos/memory.py`, `dass_aos/doctor.py`
  - `dass_aos/native/claude.py`, `dass_aos/native/antigravity.py`
  - `dass_aos/telemetry.py`, `dass_aos/tui/app.py`, `dass_aos/tui/widgets.py`
  - `README.md`, `tests/test_*.py`
- **ADRs vinculados**: `ADR-003` (base motor + `.local.md`), `ADR-005` (generador nativo por herramienta), `ADR-008` (enrutado por riesgo y presupuesto *always-on*), `ADR-010` (TUI opcional y telemetría local).
- **Gotchas a considerar**:
  - `templates-fuera-del-paquete.md` (editar siempre `dass_aos/templates/`, nunca solo `.aos/`).
  - `windows-cp1252-encoding.md` (decodificar salida de `rtk gain` en UTF-8 con `errors="replace"`).
  - `tokens-por-proyecto-atribucion.md` (mantener telemetría defensiva y rápida en `telemetry.py`).
- **Riesgo (ADR-008)**: **Medio** (entrega/hooks en `adapt-native` y contratos de `sync.py` / `config.json`) → revisión con recibo de **1 lente** en Fase 5.
- **Puntos de fallo a vigilar**:
  - Hook de RTK que reescriba `aos verify`, `aos scan`, `semgrep --json` o `checkov -o json` y rompa parsers o esconda evidencia.
  - Duplicación de hook si el usuario ya ejecutó `rtk init -g` en `~/.claude/settings.json`.
  - Aumento del tamaño *always-on* en `CLAUDE.md`/`GEMINI.md`/`AGENTS.md` (vigilar métrica de `aos doctor`).

## Fases de Ejecución Atómica
> Cada fase termina con su línea `Gate:` (comando exacto y resultado esperado). Una fase no empieza hasta que la anterior la pasa.

- [ ] Fase 1: Bloque gestionado (*always-on*), `response_style` y poda de tokens (`sync.py`, `bootstrap.py`)
  - Añadir clave opcional `"response_style": "concise"` (`"concise" | "caveman" | "normal"`) en `.aos/config.json` (con fallback a `"concise"` en repos existentes sin romper compatibilidad).
  - Podar verbosidad del bloque gestionado en `dass_aos/sync.py` (`build_managed_block`) para que el total de caracteres *always-on* sea menor o igual al actual tras añadir las nuevas reglas.
  - Añadir en el bloque gestionado:
    - **Minimalismo (Ponytail)**: *Decision Ladder* en 4–5 líneas (YAGNI → reutilizar en repo → stdlib → nativo → código mínimo), dejando explícito que nunca salta contratos ni gates.
    - **Estilo de respuesta (Caveman / Concisión)**: según `response_style` para respuestas al usuario; subagente↔orquestador en caveman estricto; **exclusión explícita** para PRDs, TRDs, planes, ADRs, contratos, gotchas y recibos de `adversarial-review`.
    - **RTK ligero** (para tools sin hook `PreToolUse`): si `rtk` está en `PATH`, prefijar comandos ruidosos (`git`, `pytest`, `npm`, `cargo`, `docker`), nunca `aos` ni comandos con salida JSON.
  - Test-first: tests para `response_style` (los 3 modos + fallback + validación), longitud *always-on* y presencia de exclusiones.
  - Gate: `python -m pytest` en verde y `python -m dass_aos doctor` sin errores/warnings nuevos.

- [ ] Fase 2: Roles del motor (`dass_aos/templates/agents/*.md`) — Ponytail + Caveman inter-agente
  - Añadir en los 7 roles de `dass_aos/templates/agents/` un **Protocolo de reporte al orquestador (caveman estricto)**: bullets telegráficos con rutas/líneas, cambios, comandos+resultado y veredicto; cero prosa de relleno, sin perder trazabilidad ni evidencia.
  - En `architect.md`, `app-builder.md` y `refactorer.md`, añadir la **Decision Ladder (Ponytail)** completa y formalizar la convención `# ponytail: <motivo>` para simplificaciones deliberadas (ya usada en el código de DASS-AOS).
  - Ejecutar `python -m dass_aos sync` y `python -m dass_aos adapt-native claude-code` para verificar la propagación a `.aos/agents/` y `.claude/agents/`.
  - Gate: `python -m pytest` + `python -m dass_aos doctor` en verde.

- [ ] Fase 3: Integración híbrida segura de RTK (`memory.py`, `doctor.py`, `native/claude.py`, `native/antigravity.py`)
  - Detectar `rtk` en `PATH` (`check_tool_installed("rtk")`) y estado del hook global (`~/.claude/settings.json`) de forma informativa en `doctor.py` / `memory.py` (nunca bloqueante ni ruidoso si `"rtk": false` en `.aos/config.json`).
  - En `dass_aos/native/claude.py`: si `rtk` está instalado, no existe hook global de `rtk` y no está deshabilitado en config, registrar vía `JsonMerge` en `.claude/settings.local.json` (`hooks.PreToolUse`) un filtro seguro que reescriba solo comandos ruidosos conocidos y **excluya explícitamente** `aos`, `dass_aos`, `semgrep`, `checkov` y banderas `--json`/`-o json`.
  - Verificar documentación de hooks de Antigravity 2.0 (`~/.gemini/antigravity/builtin/skills/agy-customizations/docs/hooks.md`) por si admite `PreToolUse`; si solo soporta `PreInvocation`, mantener la vía de instrucción ligera de Fase 1.
  - Test-first: tests unitarios de detección de `rtk`, no duplicación con `~/.claude/settings.json`, exclusión de comandos `aos`/JSON e idempotencia de `JsonMerge`.
  - Gate: `python -m pytest` + `python -m dass_aos doctor` en verde.

- [ ] Fase 4: Métricas `rtk gain` en TUI (`telemetry.py`, `tui/app.py`, `tui/widgets.py`)
  - Añadir en `dass_aos/telemetry.py` un lector defensivo de `rtk gain` (solo si `rtk` está en `PATH`, timeout ≤2s, cacheado por TTL para no bloquear la TUI, decodificación UTF-8 segura en Windows).
  - Mostrar sección compacta **"Ahorro RTK"** en la pestaña 7 (Tokens) de `aos tui` (tokens ahorrados y porcentaje); si `rtk` no está instalado, mostrar pista discreta de una línea.
  - Test-first: tests con salida simulada de `rtk gain`, timeout, salida malformada y `rtk` ausente.
  - Gate: `python -m pytest` en verde.

- [ ] Fase 5: Docs, verificación en vivo (`live-verify`) y revisión con recibo (`adversarial-review`)
  - Actualizar `README.md` (tabla de dependencias opcionales con `rtk`, opción `response_style` y modo conciso).
  - *(Opcional a confirmar)* Añadir plantilla ligera `brief` (`aos spec new brief` → `.aos/specs/NNN-<slug>.brief.md`, ~25 líneas: Qué cambia, Por qué, Impacto/Riesgos, Verificación, Rollback) para cambios medianos sin PRD+TRD ni plan completo.
  - `live-verify`: ejecutar `aos refresh`, `aos doctor`, `aos sync`, `aos adapt-native` y abrir `aos tui` para verificar la pestaña 7 y cero regresiones visuales/encoding.
  - `adversarial-review` (1 lente, riesgo medio): congelar diff y auditar hook RTK (exclusiones y no duplicación), compatibilidad retroactiva de `.aos/config.json` y presupuesto *always-on*.
  - Cierre: `python -m dass_aos verify` + `python -m dass_aos scan --dry-run`, marcar plan y anotar lección en `.aos/knowledge/lessons/LEDGER.md` si aplica.
  - Gate: recibo anotado, `aos verify` y `aos doctor` en verde.

## Registro de Preguntas y Decisiones (Discovery Trail)
- **Pregunta:** Alcance de integración de RTK en DASS-AOS.
- **Opciones:** Híbrido seguro (doctor/refresh + adapt-native Claude Code + instrucción ligera + TUI) / Pasivo + TUI / Agresivo (envolver `aos verify`).
- **Decisión:** **Híbrido seguro** (sin envolver `aos verify` ni alterar salidas JSON, y sin duplicar `rtk init -g`).
- **Fecha:** 2026-11-22

- **Pregunta:** Cómo aplicar Caveman en comunicación y respuestas.
- **Opciones:** Doble nivel + configurable en `.aos/config.json` / Fijo sin config / Caveman full en todo el chat.
- **Decisión:** **Doble nivel + configurable** (`response_style`: `concise | caveman | normal` para respuestas al usuario; caveman estricto entre subagente↔orquestador; excluido en specs, planes, ADRs, contratos, gotchas y recibos).
- **Fecha:** 2026-11-22

- **Pregunta:** Dónde colocar las reglas de Ponytail (*Decision Ladder*).
- **Opciones:** Bloque gestionado ultra-compacto + detalle en roles / Solo en roles.
- **Decisión:** **Bloque gestionado ultra-compacto** (4–5 líneas, podando texto actual para bajar peso *always-on*) + detalle y convención `# ponytail:` en `architect`, `app-builder` y `refactorer`.
- **Fecha:** 2026-11-22

- **Pregunta:** ¿Crear PRD/TRD formal antes del plan?
- **Opciones:** PRD+TRD + plan / Directo al plan.
- **Decisión:** **Directo al plan con sección corta de impacto/trazabilidad**; además queda anotada la necesidad de un formato ligero tipo `brief` en DASS-AOS para cambios que no ameritan PRD+TRD ni plan completo pero sí dejar traza de impacto.
- **Fecha:** 2026-11-22

## Registro de Bloqueos
- (ninguno)
