---
id: 202612112023
type: prd
status: approved
tags: [spec/prd, harness, tokens, claude-code, antigravity]
created: 2026-12-11
---

# PRD: Harness lean por evidencia

> Para quien trabaja con Claude Code o Antigravity sobre un proyecto DASS-AOS: menos coste y tiempo por tarea, quitando estructura que los modelos actuales ya no necesitan, sin perder las salvaguardas.

## Problema
El harness acumula estructura pensada para modelos anteriores. El artículo "Unhobbling agent harnesses" (claude.dev, 2026-12-08) mide su sobrecoste en un benchmark de juguete, sin ganar precisión:
- delegación obligatoria a especialistas: +55 % de coste por ticket;
- rituales de verificación ("vuelve a comprobar"): +23 %;
- palabras de refuerzo ("be extra careful"): +11 %;
- presupuestos ocultos o demasiado pequeños: 41 % frente a 100 % de tickets resueltos.

Evidencia local:
- `pre-task.md` impone 11 pasos "Obligatorio", entre ellos declarar un rol, confirmar un refresh que el hook ya garantiza y lanzar `aos verify` completo (~125 s) como línea base en cada tarea.
- `phased-delivery` §4 obliga a "un agente por fase".
- adapt-native publica 7 roles fijos como subagentes de Claude Code (`.claude/agents/`).
- La telemetría ya captura los rate limits 5h/7d y los tokens por proyecto, pero el agente no los ve: solo la TUI.
- `aos verify` falla en la rama (3 tests de `test_telemetry`), así que todos los gates arrancan en rojo.

Los números del artículo son de modelos Claude 5. Para Antigravity son una hipótesis.

## Usuario y contexto
- **Quién lo usa**: el desarrollador que trabaja en un proyecto DASS-AOS con Claude Code o Antigravity (`agy`).
- **Cuándo y dónde**: en cada tarea, porque el bloque gestionado, los hooks y las skills se cargan siempre o casi siempre.
- **Qué hace hoy en su lugar**: tolera el sobrecoste o se salta pasos a mano.

## Alcance
- **Dentro**:
  - Gates en verde y una línea base medida antes de tocar el harness.
  - Delegación opcional: solo los roles con un motivo de delegación propio se publican como subagentes.
  - Pre-task y bloque gestionado reescritos como objetivo, porqué y cuándo aplica, sin palabras de refuerzo, con un perfil por herramienta.
  - Señales de recursos visibles al agente en el refresh: hora, rate limits y tokens del proyecto.
  - `aos doctor` detecta estos anti-patrones en las plantillas.
- **Fuera (no-objetivos)**:
  - Quitar salvaguardas reales: contratos, evidencia = dato, `deny_paths`, nada destructivo sin confirmación, verificador independiente en tier alto.
  - Cambiar la TUI.
  - Un sistema de evals automático completo (se mide con telemetría y `aos doctor`).
  - `aos report` (canal de fricciones) y el formato caveman: quedan para un plan posterior.

## Criterios de aceptación (medibles)
- [ ] **CA-1**: `aos verify` pasa en verde en la rama (lint + tests).
- [ ] **CA-2**: existe una línea base registrada en el plan 014 (tokens always-on por archivo según `aos doctor`, bytes de `pre-task.md`, subagentes publicados, duración de `aos verify`), y al cierre la misma medición muestra menos o igual en cada una.
- [ ] **CA-3**: `aos adapt-native claude-code` publica en `.claude/agents/` solo los roles marcados como delegables: los de solo lectura, que imponen un límite (`reviewer`, `adversarial-verifier`, `security-auditor`). Los demás siguen en `.aos/agents/` como referencia bajo demanda.
- [ ] **CA-4**: ninguna plantilla de `dass_aos/templates/` ni el bloque gestionado obliga a delegar ("un agente por fase", "asumir rol"), y el pre-task no exige línea base de tests cuando la tarea no toca código con tests.
- [ ] **CA-5**: `aos doctor` avisa (WARN, sin bloquear) de palabras de refuerzo, delegación obligatoria y rituales de verificación en plantillas e instrucciones. Al cierre, las plantillas de DASS-AOS no generan ningún aviso, salvo excepciones marcadas como límite.
- [ ] **CA-6**: el perfil puede fijarse por herramienta (`harness_profile` acepta un objeto `{herramienta: perfil}`). Con `claude-code: minimal` y `antigravity: standard`, `CLAUDE.md` sale lean y `GEMINI.md`/`AGENTS.md` conservan el ciclo explícito.
- [ ] **CA-7**: `aos refresh` (y el hook de sesión de las dos herramientas) incluye una línea `Recursos` con la hora local. En Claude Code añade además el % de las ventanas 5h/7d (si hay datos) y los tokens de las sesiones del proyecto activas en las últimas 24 h. En Antigravity solo la hora, porque su cuota no está expuesta en local. Si falta alguna fuente, esa parte se omite sin error.

## Riesgos de producto
- La guía del artículo no se cumpla igual en los modelos de Antigravity. Se mitiga con el perfil por herramienta (CA-6) y midiendo antes de cambiar agy.
- Quitar estructura haga que el agente se salte un gate real. Se mitiga dejando intactas las salvaguardas listadas en "Fuera".

## Preguntas abiertas
- [ ] ¿Se baja agy a `minimal` tras medir? Se decide al cierre, con datos de telemetría.

## Referencias
- **TRD**: `004-harness-lean-por-evidencia.trd.md`
- **Plan**: `.aos/plans/active/014-harness-lean-por-evidencia.md`
- **Fuente**: https://claude.dev/blog/unhobbling-agent-harnesses/
