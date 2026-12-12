---
id: 202612112023
type: trd
status: approved
tags: [spec/trd, harness, sync, native, doctor, memory]
created: 2026-12-11
prd: 004-harness-lean-por-evidencia.prd.md
---

# TRD: Harness lean por evidencia

> Cómo se construye y por qué así. **No repite el PRD: lo cita.**

## Contexto
- **PRD**: `004-harness-lean-por-evidencia.prd.md`, cubre `CA-1`..`CA-7`.
- **Archivos y componentes previstos**:
  - `tests/test_telemetry.py` / `dass_aos/telemetry.py`: los 3 fallos actuales (`CA-1`).
  - `dass_aos/templates/agents/*.md` + `dass_aos/native/claude.py`: el campo `delegable` en el frontmatter del rol filtra qué se publica en `.claude/agents/` (`CA-3`).
  - `dass_aos/templates/hooks/pre-task.md`, `post-task.md`, `session-start.md`, `dass_aos/templates/skills/specs/phased-delivery.md`: se reescriben sin delegación obligatoria ni refuerzos (`CA-4`).
  - `dass_aos/sync.py`: `harness_profile` por herramienta y bloque gestionado lean (`CA-6`).
  - `dass_aos/doctor.py`: lint de anti-patrones (`CA-5`).
  - `dass_aos/memory.py`: línea de recursos en `run_memory_refresh` (`CA-7`).

## Arquitectura y límites
- **Componentes tocados**: plantillas del motor, `sync`, `native/claude`, `doctor` y `memory`.
- **Fronteras**:
  - Las plantillas son compartidas por todas las herramientas. Se reescriben con un lenguaje neutro: objetivo, porqué y cuándo aplica. No contienen nada específico de un modelo.
  - Lo que difiere por herramienta vive solo en el bloque gestionado (`build_managed_block`), según su perfil.
  - El lint de `doctor` es solo diagnóstico (WARN) y nunca bloquea, igual que el resto de `aos doctor`.
  - La línea de recursos es de solo lectura. Reutiliza `rate_limits.load_rate_limits` y la telemetría existente, en stdlib, y si una fuente falla se omite en silencio.

## Contratos
- **HTTP / eventos**: sin cambios.
- **`.aos/config.json` → `harness_profile`**: acepta `"standard" | "minimal"` (como hoy, para todas las herramientas) **o** un objeto `{"<herramienta>": "standard"|"minimal", "default": ...}`. Las claves son las de `TOOL_FILES`. Una clave o valor inválido produce el mismo `ValueError` que hoy. Retrocompatible: el string sigue valiendo.
- **Frontmatter de rol** (`.aos/agents/<rol>.md`): nuevo campo opcional `delegable: true|false`, por defecto `false`. Lo llevan a `true` solo los roles que imponen un límite de herramientas (sin `Edit`/`Write`): `reviewer` (lentes en paralelo de `adversarial-review`), `adversarial-verifier` (verificador independiente, nunca el autor) y `security-auditor`. Los roles que escriben (`app-builder`, `architect`, `refactorer`, `qa-tester`) no añaden límite: el agente principal ya puede hacer su trabajo.
- **Salida de `aos refresh`**: nueva sección `Recursos` de 1 línea, con este formato: `hora <YYYY-MM-DD HH:MM> · Claude 5h <n>% (reset HH:MM) · 7d <n>% · tokens proyecto 24h <n>`. Cada parte se omite si no hay dato.

## Decisiones
- **Perfil por herramienta en vez de un único perfil global**: la evidencia del artículo es de modelos Claude. Para agy se conserva el ciclo explícito (`standard`) hasta medir. Alternativa descartada: plantillas duplicadas por herramienta, porque mantener dos copias de cada hook acabaría divergiendo.
- **`delegable` en el rol en vez de borrar roles**: los roles siguen siendo documentación útil bajo demanda (`.aos/agents/`). Lo que causa el sobrecoste es publicarlos como subagentes y exigir "asumir rol". Alternativa descartada: convertirlos en skills, porque duplica contenido sin una ganancia medible ahora.
- **Punto 1 de la propuesta (revisión intermedia) sin cambios**: `phased-delivery` §5 ya usa solo gates deterministas por fase y §7 revisa una vez al final. Se deja como está.
- **Recursos en `refresh` en vez de un hook por turno**: en Claude Code `SessionStart` ya corre en `startup|resume|clear|compact`, y en agy el hook `PreInvocation` inyecta una vez por conversación. No se añade coste por turno.

## Riesgos técnicos
- El lint de refuerzos da falsos positivos en salvaguardas legítimas ("nunca `git add -A`"). Mitigación: solo avisa de los términos en mayúsculas (`IMPORTANT|MUST|CRITICAL|OBLIGATORIO`) y de frases de delegación/ritual. "nunca" en minúscula, con su porqué, se permite.
- Un `harness_profile` en forma de objeto rompería a lectores antiguos. Mitigación: solo `sync.resolve_harness_profile` lee el campo (comprobado con grep).

## Verificación
- `aos verify` en cada fase; tests nuevos en `tests/test_sync.py`, `tests/test_native.py` (o equivalente), `tests/test_doctor.py` y `tests/test_memory.py`.
- Medición de línea base contra cierre (`CA-2`) anotada en el plan.
- `live-verify` del CLI: `aos adapt-native claude-code --yes`, `aos sync`, `aos doctor` y `aos refresh` ejecutados de verdad, revisando la salida.
