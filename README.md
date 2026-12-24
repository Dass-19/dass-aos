<p align="center">
  <img src="docs/assets/logo.svg" width="460" alt="DASS-AOS">
</p>

<h3 align="center">Agent Operating System</h3>

<p align="center">
  Memoria persistente, contratos verificables y gates por riesgo para agentes de IA,<br>
  con un centro de mando en terminal. Todo en <code>.aos/</code>, dentro de tu repo.
</p>

<p align="center">
  <img src="docs/assets/accent-bar.svg" width="520" alt="">
</p>

<p align="center">
  <a href="https://python.org"><img src="https://img.shields.io/badge/python-3.8%2B-537195?style=flat-square" alt="Python 3.8+"></a>
  <img src="https://img.shields.io/badge/platform-windows%20%7C%20linux%20%7C%20macos-5b635d?style=flat-square" alt="Plataformas">
  <img src="https://img.shields.io/badge/core-stdlib%20only-b89146?style=flat-square" alt="Solo biblioteca estándar">
  <img src="https://img.shields.io/badge/local--first-sin%20telemetría-844747?style=flat-square" alt="Local-first">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-5b635d?style=flat-square" alt="MIT"></a>
</p>

<p align="center">
  <a href="#instalación">Instalación</a> ·
  <a href="#cómo-funciona">Cómo funciona</a> ·
  <a href="#centro-de-mando">Centro de mando</a> ·
  <a href="#arquitectura">Arquitectura</a> ·
  <a href="#comandos">Comandos</a> ·
  <a href="#configuración">Configuración</a>
</p>

<p align="center">
  <img src="docs/assets/tui/resumen.svg" alt="aos tui: pestaña Resumen con plan activo, agentes, Git y salud del harness">
</p>

Los agentes de IA escriben buen código, pero empiezan cada sesión desde cero. No recuerdan el bug que ya arreglaron, inventan un endpoint si suena razonable y dan una tarea por terminada sin ejecutar los tests.

**DASS-AOS** cubre ese hueco. Es un CLI que se instala en cualquier repositorio, sin importar el stack, y les da a **Claude Code**, **Antigravity**, **Codex**, **Cursor**, **Windsurf**, **Gemini CLI** y **OpenCode** tres cosas: memoria entre sesiones, contratos que no pueden saltarse y verificación proporcional al riesgo. Todo vive en `.aos/` como texto plano versionado con el resto del código. Tú decides qué se construye; el agente lo hace y deja la evidencia.

<p align="center">
  <img src="docs/assets/brand/pilares.svg" width="880" alt="Seis pilares: memoria, contratos, verificación, riesgo, harness lean y control">
</p>

---

## Instalación

```bash
pip install git+https://github.com/Dass-19/dass-aos.git
aos init claude-code antigravity      # o codex · opencode · gemini-cli · cursor · windsurf
aos tui                               # con el extra [tui]
```

El núcleo no tiene dependencias: solo la biblioteca estándar de Python ≥ 3.8. Lo demás es opcional:

| Extra | Para qué | Instala |
|---|---|---|
| `[tui]` | El centro de mando `aos tui` (Python ≥ 3.9) | `textual`, `orjson` |
| `[fast]` | Parseo JSON/JSONL acelerado en telemetría con fallback transparente a stdlib | `orjson` |
| `[rag]` | Búsqueda semántica en `aos context`; sin él la búsqueda es léxica (`FTS5`/BM25) | `fastembed`, `sqlite-vec` |
| `[scan]` | Análisis de seguridad e IaC en `aos scan` | `semgrep`, `checkov` |

`aos init` prepara el repo de una vez:
- **Crea `.aos/`** y detecta tus comandos de lint y tests a partir de `package.json`, `pyproject.toml`, `Cargo.toml` o `go.mod`.
- **Escribe el archivo de instrucciones** de cada herramienta que elijas (`CLAUDE.md`, `GEMINI.md`, `AGENTS.md`…). Solo regenera su bloque gestionado; lo que escribas en `## Notas personalizadas del proyecto` no se toca.
- **Genera los nativos** de Claude Code y Antigravity: subagentes, skills y hook de inicio de sesión.
- **Instala dos hooks de Git**:
  - `pre-commit`: bloquea secretos (`deny_paths`) y pasa el lint. Tarda segundos.
  - `pre-push`: ejecuta `aos verify` completo, una vez por push.

Para traer mejoras a un proyecto que ya lo usa: `pip install -U …` y después `aos update`. En una sola pasada actualiza versión, `protected_paths`, `pre_commit.py`, hooks de Git, scripts `skills/bin/*.py` y plantillas `plans/templates/*.md` sin modificar, sincroniza bloques y regenera los nativos. Tus `*.local.md`, archivos editados a mano y notas se respetan.

---

## Cómo funciona

<p align="center">
  <img src="docs/assets/brand/ciclo.svg" width="880" alt="Ciclo: sesión, contexto, ejecución, verificación y cierre">
</p>

Cada tarea pasa por el mismo ciclo. No hace falta pedírselo al agente: las instrucciones y los hooks que genera `aos init` ya lo guían.

1. **Sesión.** Al abrirla, `aos refresh` le entrega al agente:
   - los gotchas abiertos, ordenados por gravedad;
   - las lecciones recientes de `LEDGER.md`;
   - las specs abiertas y la siguiente tarea del plan activo;
   - los recursos disponibles: hora y, en Claude Code, el uso de las ventanas 5h/7d y los tokens de las últimas 24 h.
2. **Contexto.** Antes de tocar un área, `aos context "<tema>"` recupera specs, contratos, ADRs y gotchas relacionados. Si el cambio es de producto, primero va un PRD con criterios de aceptación medibles y luego un TRD que explica cómo construirlo.
3. **Ejecución.** El plan prioriza *vertical slices* divididos en fases, cada una con un `Gate:` **aislado** a lo tocado (`aos verify --tests <rutas>` o `--changed`). Los tests siguen estructura **AAA** (*Arrange-Act-Assert*) y principios **F.I.R.S.T.**; endpoints, eventos y esquemas salen de `.aos/contracts/` (OpenAPI 3.x, CloudEvents). Si falta uno, se declara antes de implementarlo.
4. **Verificación.** Al cierre se ejecuta la suite completa (`aos verify`), `aos scan` y `aos risk` clasifica el diff:
   - **TIER 0**: solo docs o tests;
   - **TIER 1**: código;
   - **TIER 4R**: contratos, migraciones, auth, CI o un cambio transversal.

   El nivel decide si además hacen falta `live-verify` (matriz de contrato API, campos/validaciones, lógica de negocio y *read-after-write*, sin mocks) y una revisión adversarial con recibo.
5. **Cierre.** La fase se marca `[x]` en el plan junto con su evidencia. Si hubo algo no obvio, queda en `LEDGER.md` o en un gotcha, y la próxima sesión ya lo sabe.

<p align="center">
  <img src="docs/assets/brand/demo-ciclo.svg" width="880" alt="Demo animada: aos refresh, aos context, aos risk y aos verify, con los gates de la tarea encendiéndose">
</p>

### Proceso proporcional al riesgo

Un cambio de una línea en la documentación no necesita la misma ceremonia que tocar la autenticación. La profundidad del proceso la deciden el riesgo y lo bien que se entiende el cambio, nunca el número de archivos ([ADR-006](.aos/decisions/ADR-006-flujo-de-entrega-del-motor.md), [ADR-008](.aos/decisions/ADR-008-enrutado-por-riesgo-y-revision-con-recibo.md)):

| Skill | Cuándo entra | Qué aporta |
|---|---|---|
| `spec-driven` | Funcionalidad con alcance de producto | PRD medible → TRD → contratos → plan que los cita |
| `phased-delivery` | Riesgo con nombre: datos, seguridad, contratos, concurrencia, entrega | *Vertical slices*, gates aislados por fase (AAA/F.I.R.S.T.), suite completa al cierre; trabaja en línea y solo delega con motivo concreto |
| `live-verify` | Cambios en UI, API, CLI o escritorio | Levanta la app real con matriz de escenarios (contrato, campos, negocio, *read-after-write*) y `run_smoke_test.py` (`.scenarios.json`/OpenAPI) |
| `adversarial-review` | TIER 1 y 4R | Busca defectos por lentes (con guía `REVIEW.md` opcional y tope de 5 observaciones menores) e intenta refutar cada hallazgo contra el código antes de corregirlo |

### Harness ligero, medido

Cada instrucción que carga el agente cuesta tokens en cada turno, así que solo se mantiene lo que demuestra su valor ([PRD 004](.aos/specs/004-harness-lean-por-evidencia.prd.md)):
- **Subagentes**: solo se publican los verificadores de solo lectura (`reviewer`, `adversarial-verifier`, `security-auditor`). Los demás roles quedan como referencia bajo demanda.
- **Hooks**: describen objetivos y su porqué, no listas de pasos obligatorios.
- **Perfil por herramienta**: `minimal` o `standard`. Por ejemplo, `CLAUDE.md` sale ligero y `GEMINI.md` conserva el ciclo explícito.
- **`aos doctor`**: detecta anti-patrones que inflan el harness (palabras de refuerzo, delegación forzada, rituales de "vuelve a comprobar"), fricciones abiertas en `.aos/knowledge/frictions.md`, validez de `protected_paths_mode` y estima los tokens que cada archivo carga siempre.

Las salvaguardas reales no se tocan: contratos, `deny_paths` (secretos), `protected_paths` (`warn` por defecto, `block` opt-in para tests de aceptación, contratos y hooks), hook `Stop` opt-in (`stop_gate: true`, tope 3 reintentos en Claude Code), nada destructivo sin confirmación y un verificador independiente en TIER 4R.

---

## Centro de mando

`aos tui` reúne en una terminal lo que pasa en el proyecto: el plan, las specs, Git y las sesiones de Claude Code y Antigravity que trabajan en él. Lee los datos en local y en solo lectura, con caché por pasada en `doctor.collect_findings()` y `orjson` opcional ([ADR-012](.aos/decisions/ADR-012-orjson-opcional-y-cache-doctor.md)): el refresh lento cae de `800–966 ms` a `~460 ms` en frío (`~221 ms` en ciclos siguientes) y la primera pantalla rápida tarda `~64 ms`.

<table>
  <tr>
    <td width="50%"><img src="docs/assets/tui/agentes.svg" alt="Agentes: sesiones, timeline de tools y tasks"></td>
    <td width="50%"><img src="docs/assets/tui/grafo.svg" alt="Grafo de subagentes y mensajes inter-agente"></td>
  </tr>
  <tr>
    <td align="center"><sub><b>Agentes</b> · sesiones, timeline de tools, tasks y límites 5h/7d</sub></td>
    <td align="center"><sub><b>Grafo</b> · subagentes, workflows y mensajes inter-agente</sub></td>
  </tr>
  <tr>
    <td><img src="docs/assets/tui/docs.svg" alt="Docs y memoria: plan, PRD, TRD, gotchas y LEDGER"></td>
    <td><img src="docs/assets/tui/diff.svg" alt="Git y diff estilo Delta"></td>
  </tr>
  <tr>
    <td align="center"><sub><b>Docs &amp; Memoria</b> · planes, PRD/TRD, ADRs, gotchas y <code>LEDGER.md</code></sub></td>
    <td align="center"><sub><b>Git &amp; Diff</b> · estilo Delta, doble gutter y resaltado intra-línea</sub></td>
  </tr>
  <tr>
    <td><img src="docs/assets/tui/consola.svg" alt="Consola: aos verify en vivo"></td>
    <td><img src="docs/assets/tui/tokens.svg" alt="Tokens: consumo por categoría, tools, sesiones y peso del harness"></td>
  </tr>
  <tr>
    <td align="center"><sub><b>Consola</b> · verify, scan, update y doctor sin bloquear la UI</sub></td>
    <td align="center"><sub><b>Tokens</b> · input, caché, output, top tools, peso del harness y costo USD</sub></td>
  </tr>
</table>

Lo que la distingue de un visor:
- **Terminal real.** PTY/ConPTY con VT100 TrueColor: abres `claude` o `agy` dentro del panel, nombras sesiones y haces zoom a pantalla completa.
- **Te avisa cuando el agente se detiene.** Si espera una aprobación o una respuesta, la TUI lo detecta (estado `PENDING`) y salta un banner, un sonido y una notificación del sistema.
- **Sabes cuánto gastas.**
  - En Claude Code, el costo es exacto: los mensajes se deduplican por `message.id:requestId`, la misma regla que usa `ccusage`.
  - En Antigravity se estima su equivalente en API (`~$`).
  - Los límites 5h/7d aparecen junto a la terminal, con una proyección de ritmo.
- **Voz.** `/voice` lee las respuestas en voz alta y omite el código y los diffs.

**Atajos:** `1`–`6` pestañas · `g` grafo · `z` zoom · `n` nueva sesión · `k` cerrar · `m` silenciar · `v` `s` `u` `y` verify/scan/update/sync · `c` compacto · `t` tema · `?` ayuda · `q` salir.

Claude Code solo expone sus límites de uso a la *status line*. Para que `aos` los vea, añade esto a `~/.claude/settings.json`:

```json
{ "statusLine": { "type": "command", "command": "python -m dass_aos statusline" } }
```

---

## Arquitectura

<p align="center">
  <img src="docs/assets/brand/arquitectura.svg" width="880" alt="Arquitectura: .aos/ como fuente única, adapt-native hacia las herramientas, aos tui observando y el CLI manteniendo el estado">
</p>

Hay una sola fuente de verdad: `.aos/` ([ADR-002](.aos/decisions/ADR-002-hibrido-cli-estado-local.md)). Alrededor de ella trabajan tres piezas:
- **El CLI** la mantiene.
- **`aos adapt-native`** la traduce al formato que espera cada herramienta.
- **`aos tui`** la observa junto con Git y las sesiones.

Los archivos nativos (`.claude/`, `.agents/`) se generan en la máquina de cada desarrollador y quedan fuera de git. Así, quien no use DASS-AOS sigue viendo un repositorio normal.

| | Claude Code | Antigravity | Codex · Cursor · Windsurf · Gemini CLI · OpenCode |
|---|---|---|---|
| Instrucciones | `CLAUDE.md` | `GEMINI.md` | `AGENTS.md` · `GEMINI.md` · `.cursorrules` · `.windsurfrules` |
| Subagentes | `.claude/agents/`, con `disallowedTools` nativo | `define_subagent` por convención | vía la skill `adapt-native` |
| Skills | `.claude/skills/` | `.agents/skills/` | vía la skill `adapt-native` |
| Inicio de sesión | hook `SessionStart` | hook `PreInvocation` (emulado) | directiva en las instrucciones |
| Visible en la TUI | sesiones, subagentes, workflows, tokens y costo | sesiones, tokens y costo estimado | — |

Los servidores MCP (`codebase-memory`, `context7`) se declaran una sola vez en `.aos/mcp-config.json` y `adapt-native` los traduce para cada herramienta. Herramientas externas como Semgrep, Checkov, playwright-cli o rtk solo se mencionan en `aos refresh` cuando tu stack las necesita.

---

## Comandos

| Comando | Qué hace |
|---|---|
| `aos init [<herramienta>...]` | Prepara el repo: `.aos/`, instrucciones, nativos y hooks de Git |
| `aos refresh [--gotchas-limit N]` | Contexto de inicio de sesión: gotchas, lecciones, specs, plan y recursos |
| `aos context [<query>] [--kind K] [--limit N] [--json]` | Busca en `.aos/` (híbrida con `[rag]`, léxica sin él) |
| `aos spec new prd\|trd --title <t>` | Crea `.aos/specs/NNN-<slug>.{prd,trd}.md` |
| `aos plan new <tipo> --title <t>` | Abre un plan: `feature`, `bugfix`, `refactor` o `security` |
| `aos risk [--json]` | Clasifica el diff en TIER 0 / 1 / 4R y sugiere skills |
| `aos verify [--type lint\|test\|migration] [--tests <rutas>] [--changed] [--compact] [--strict]` | Ejecuta gates aislados por fase (`shell=False`) o la suite completa al cierre |
| `aos scan [--tool semgrep\|checkov] [--dry-run]` | Análisis de seguridad (SAST) e IaC |
| `aos doctor [--strict]` | Audita el harness sin modificar nada |
| `aos status [--json]` | Estado del trabajo: `Working`, `Checking`, `Ready` o `Needs decision` |
| `aos generate-client --contract <ruta>` | Genera un cliente tipado desde OpenAPI |
| `aos sync` · `aos update` | Regenera bloques gestionados · actualiza `.aos/`, hooks, scripts/plantillas no editados y nativos en una sola pasada |
| `aos adapt-native <herramienta> [--dry-run] [--yes]` | Genera los nativos de `claude-code` o `antigravity` |
| `aos tui [--interval <seg>]` | Abre el centro de mando |
| `aos statusline` | Hook de *status line* de Claude Code: guarda los límites 5h/7d |

---

## Configuración

Todo se ajusta en `.aos/config.json`:

```jsonc
{
  "lint_command": "ruff check .",                  // lo detecta aos init
  "test_command": "pytest -q",
  "migration_command": null,
  "response_style": "concise",                     // concise · caveman · normal
  "harness_profile": { "claude-code": "minimal",   // un valor global o uno por herramienta
                       "antigravity": "standard" },
  "deny_paths": [".env", ".env.*", "*.pem", "*.key", ".ssh/"],
  "protected_paths": [".aos/contracts/", ".aos/hooks/", "tests/acceptance/"],
  "protected_paths_mode": "warn",                  // warn (defecto) · block
  "stop_gate": false,                              // opt-in: hook Stop en Claude Code (≤3 reintentos)
  "tools": ["claude-code", "antigravity"]
}
```

Los roles y skills del motor se amplían sin editarlos ([ADR-003](.aos/decisions/ADR-003-base-motor-agregados-locales.md)):
- **Ampliar uno existente**: lo que pongas en `.aos/agents/<rol>.local.md` o en `.aos/skills/specs/<skill>.local.md` se anexa en cada `aos sync`.
- **Crear uno propio**: un archivo nuevo sin el sufijo `.local` es un rol o skill exclusivo del proyecto.

Las actualizaciones del motor nunca pisan ninguno de los dos.

```text
.aos/
├── config.json · mcp-config.json
├── contracts/{http,events,schemas}/   OpenAPI 3.x y CloudEvents
├── specs/                             NNN-<slug>.prd.md · .trd.md
├── plans/{active,archive,templates}/
├── knowledge/{gotchas,lessons}/       gotchas · LEDGER.md
├── decisions/                         ADRs
├── agents/ · skills/specs/            motor + *.local.md
├── hooks/                             session-start · pre-task · post-task · pre_commit.py
└── ci/                                GitHub Actions y GitLab (Semgrep + Checkov)
```

---

## Desarrollo

```bash
ruff check .
python -m unittest discover -b -s tests -p "test_*.py"   # 225 tests (2 skipped)
aos verify --tests tests/test_verifier.py                # gate aislado por fase
```

Este repositorio usa su propia carpeta [`.aos/`](.aos/) para gestionar planes, decisiones y memoria. Más detalle en [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md), [CONTRIBUTING.md](CONTRIBUTING.md) y las [decisiones de diseño](.aos/decisions/).

<p align="center">
  <img src="docs/assets/accent-bar.svg" width="420" alt="">
</p>

<p align="center">
  <sub>Licencia <b>MIT</b> — ver <a href="LICENSE">LICENSE</a></sub>
</p>
