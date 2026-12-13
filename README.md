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

**DASS-AOS** es un CLI *stack-agnostic* que se instala en cualquier repositorio y les da a **Claude Code**, **Antigravity**, **Codex**, **Cursor**, **Windsurf**, **Gemini CLI** y **OpenCode** lo que no traen de serie:
- memoria entre sesiones;
- contratos que el agente no puede inventarse;
- verificación proporcional al riesgo antes de dar algo por terminado.

El estado vive en `.aos/` como texto plano versionado, sin *vendor lock-in*. Tú apruebas planes y decisiones; el agente ejecuta y deja la evidencia.

<p align="center">
  <img src="docs/assets/pilares.svg" width="880" alt="Seis pilares: memoria, contratos, verificación, riesgo, harness lean y control">
</p>

---

## Instalación

```bash
pip install git+https://github.com/Dass-19/dass-aos.git
aos init claude-code antigravity      # también: codex · opencode · gemini-cli · cursor · windsurf
aos tui                               # requiere el extra [tui]
```

El núcleo usa solo la biblioteca estándar de Python ≥ 3.8. Los extras son opcionales:

| Extra | Añade | Dependencias |
|---|---|---|
| `[tui]` | Centro de mando `aos tui` (Python ≥ 3.9) | `textual` |
| `[rag]` | Búsqueda semántica híbrida en `aos context` (sin él: léxica `FTS5`/BM25) | `fastembed`, `sqlite-vec` |
| `[scan]` | SAST e IaC en `aos scan` | `semgrep`, `checkov` |

`aos init` hace cuatro cosas:
- crea `.aos/` con los comandos de lint/test autodetectados (`package.json`, `pyproject.toml`, `Cargo.toml`, `go.mod`);
- escribe solo el archivo de instrucciones de cada herramienta elegida, preservando tus notas;
- genera los nativos de Claude Code y Antigravity;
- instala dos hooks de Git: **`pre-commit`** (guarda `deny_paths` + lint) y **`pre-push`** (`aos verify` completo).

Para actualizar un proyecto existente: `pip install -U …` y después `aos update`. Tus `*.local.md` y notas no se tocan.

---

## Cómo funciona

<p align="center">
  <img src="docs/assets/ciclo.svg" width="880" alt="Ciclo: sesión, contexto, ejecución, verificación y cierre">
</p>

| Etapa | Qué ocurre | Comandos |
|---|---|---|
| **1 · Sesión** | El hook de inicio inyecta gotchas abiertos por gravedad, lecciones de `LEDGER.md`, specs abiertas, la siguiente tarea del plan y los recursos (hora, límites 5h/7d, tokens 24 h) | `aos refresh` |
| **2 · Contexto** | Antes de editar, el agente recupera specs, contratos, ADRs y gotchas del tema. Si es producto: PRD con criterios medibles → TRD → contrato | `aos context` · `aos spec new` |
| **3 · Ejecución** | Plan por fases, cada una con su `Gate:`. Solo se implementa lo declarado en `.aos/contracts/` (OpenAPI 3.x, CloudEvents) | `aos plan new` · `aos tui` |
| **4 · Verificación** | El diff se clasifica en TIER 0 / 1 / 4R por áreas sensibles y alcance; el nivel decide si hace falta `live-verify` y `adversarial-review` | `aos risk` · `aos verify` · `aos scan` |
| **5 · Cierre** | Fase `[x]` con evidencia; la lección no obvia va a `LEDGER.md` o a un gotcha, y la siguiente sesión ya la conoce | `aos sync` |

<p align="center">
  <img src="docs/assets/demo-ciclo.svg" width="820" alt="Demo animada: aos refresh, aos context, aos risk y aos verify en una tarea">
</p>

**Entrega por riesgo.** La profundidad del proceso depende del riesgo y de la comprensión del cambio, nunca del número de archivos ([ADR-006](.aos/decisions/ADR-006-flujo-de-entrega-del-motor.md), [ADR-008](.aos/decisions/ADR-008-enrutado-por-riesgo-y-revision-con-recibo.md)).

| Skill | Se activa con | Garantiza |
|---|---|---|
| `spec-driven` | Funcionalidad con alcance de producto | PRD medible → TRD → contratos → plan enlazado |
| `phased-delivery` | Riesgo nombrado: datos, seguridad, contratos, concurrencia, entrega | Fases con gate, en línea por defecto; delega solo con motivo |
| `live-verify` | Cambios en UI, API, CLI o escritorio | La app se levanta y se ejercita de verdad (≤ 3 rondas) |
| `adversarial-review` | TIER 1 / 4R | Lentes por tier; cada hallazgo se intenta refutar contra el código antes de corregir |

**Harness lean.** Medimos antes de añadir estructura ([PRD 004](.aos/specs/004-harness-lean-por-evidencia.prd.md)):
- Solo los roles de solo lectura (`reviewer`, `adversarial-verifier`, `security-auditor`) se publican como subagentes.
- Los hooks expresan objetivos condicionales, no rituales.
- `aos doctor` avisa de palabras de refuerzo, delegación obligatoria y rituales de verificación.
- El perfil `minimal` / `standard` se elige por herramienta.

---

## Centro de mando

`aos tui` es un panel interactivo sobre `.aos/`, Git y las sesiones locales de Claude Code y Antigravity. Lee todo en local y en solo lectura. Arranca en < 170 ms al primer pintado y refresca con ticks de ~43 ms.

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

| | |
|---|---|
| **Terminal embebido** | PTY / ConPTY con VT100 TrueColor: conecta con `claude` / `agy`, crea sesiones nombradas y hace zoom a pantalla completa |
| **Alertas `PENDING`** | Detecta cuando un agente espera tu aprobación y avisa con banner, sonido y notificación del SO |
| **Voz** | `/voice` lee en voz alta las respuestas, sin código ni diffs |
| **Límites 5h/7d** | Chip en la barra, botón que envía `/usage` y proyección de ritmo en Tokens |
| **Costo** | Exacto en Claude Code (deduplicado por `message.id:requestId`) y estimado `~$` en Antigravity |

**Atajos:** `1`–`6` pestañas · `g` grafo · `z` zoom · `n` nueva sesión · `k` cerrar · `m` silenciar · `v` `s` `u` `y` verify/scan/update/sync · `c` compacto · `t` tema · `?` ayuda · `q` salir.

Para activar los límites 5h/7d de Claude Code, añade esto en `~/.claude/settings.json`:

```json
{ "statusLine": { "type": "command", "command": "python -m dass_aos statusline" } }
```

---

## Arquitectura

<p align="center">
  <img src="docs/assets/arquitectura.svg" width="880" alt="Arquitectura: .aos/ como fuente única, adapt-native hacia las herramientas, aos tui observando y el CLI manteniendo el estado">
</p>

`.aos/` es la fuente única ([ADR-002](.aos/decisions/ADR-002-hibrido-cli-estado-local.md)):
- el CLI la mantiene;
- `aos adapt-native` la traduce al formato de cada herramienta;
- `aos tui` la observa junto a Git y las sesiones.

Los nativos se generan por desarrollador y quedan fuera de git.

| Capacidad | Claude Code | Antigravity | Codex · Cursor · Windsurf · Gemini CLI · OpenCode |
|---|---|---|---|
| Instrucciones | `CLAUDE.md` | `GEMINI.md` | `AGENTS.md` · `GEMINI.md` · `.cursorrules` · `.windsurfrules` |
| Subagentes | `.claude/agents/` con `disallowedTools` (nativo) | `define_subagent` (convención) | vía skill `adapt-native` |
| Skills | `.claude/skills/` | `.agents/skills/` | vía skill `adapt-native` |
| Inicio de sesión | Hook `SessionStart` (nativo) | Hook `PreInvocation` (emulado) | directiva en instrucciones |
| Telemetría en TUI | sesiones, subagentes, workflows, tokens, costo | sesiones, tokens, costo estimado | — |

Los servidores MCP (`codebase-memory`, `context7`) se declaran de forma neutral en `.aos/mcp-config.json`. Las dependencias externas (Semgrep, Checkov, playwright-cli, rtk…) solo se avisan en `aos refresh` cuando aplican a tu stack.

---

## Comandos

| Comando | Función |
|---|---|
| `aos init [<herramienta>...]` | Inicializa `.aos/`, instrucciones, nativos y hooks de Git |
| `aos refresh [--gotchas-limit N]` | Contexto de inicio de sesión: gotchas, lecciones, specs, plan y recursos |
| `aos context [<query>] [--kind K] [--limit N] [--json]` | RAG local sobre `.aos/` (híbrido o `FTS5`) |
| `aos spec new prd\|trd --title <t>` | Crea `.aos/specs/NNN-<slug>.{prd,trd}.md` |
| `aos plan new <tipo> --title <t>` | Plan activo: `feature` · `bugfix` · `refactor` · `security` |
| `aos risk [--json]` | Clasifica el diff en TIER 0 / 1 / 4R y sugiere skills |
| `aos verify [--type lint\|test\|migration] [--strict]` | Ejecuta lint, tests y migraciones de `config.json` |
| `aos scan [--tool semgrep\|checkov] [--dry-run]` | SAST e IaC |
| `aos doctor [--strict]` | Auditoría del harness (solo lectura) con lint de anti-patrones |
| `aos status [--json]` | `Working` · `Checking` · `Ready` · `Needs decision`, derivado de archivos |
| `aos generate-client --contract <ruta>` | Stubs de cliente tipados desde OpenAPI |
| `aos sync` · `aos update` | Regenera bloques gestionados · migra `.aos/` a la versión instalada |
| `aos adapt-native <herramienta> [--dry-run] [--yes]` | Genera los nativos de `claude-code` o `antigravity` |
| `aos tui [--interval <seg>]` | Centro de mando |
| `aos statusline` | Hook *statusLine* de Claude Code: guarda los límites 5h/7d (`python -m dass_aos statusline` es la variante más rápida) |

---

## Configuración

`.aos/config.json`:

```jsonc
{
  "lint_command": "ruff check .",                  // autodetectado por stack
  "test_command": "pytest -q",
  "migration_command": null,
  "response_style": "concise",                     // concise · caveman · normal
  "harness_profile": { "claude-code": "minimal",   // global o por herramienta
                       "antigravity": "standard" },
  "deny_paths": [".env", ".env.*", "*.pem", "*.key", ".ssh/"],
  "tools": ["claude-code", "antigravity"]
}
```

Los roles y skills del motor se extienden sin tocarlos ([ADR-003](.aos/decisions/ADR-003-base-motor-agregados-locales.md)):
- `.aos/agents/<rol>.local.md` y `.aos/skills/specs/<skill>.local.md` se anexan en cada `aos sync`;
- un archivo nuevo sin `.local` crea un rol o skill propio del proyecto.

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
python -m unittest discover -b -s tests -p "test_*.py"   # 202 tests
```

Arquitectura en [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) · contribución en [CONTRIBUTING.md](CONTRIBUTING.md) · decisiones en [`.aos/decisions/`](.aos/decisions/). DASS-AOS se desarrolla con DASS-AOS.

<p align="center">
  <img src="docs/assets/accent-bar.svg" width="420" alt="">
</p>

<p align="center">
  <sub>Licencia <b>MIT</b> — ver <a href="LICENSE">LICENSE</a></sub>
</p>
