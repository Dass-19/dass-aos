---
id: 202612241055
type: decision
status: vigente
created: 2026-12-24
---

# ADR-012: `orjson` opcional para telemetría y caché por pasada en `doctor.collect_findings()`

## Contexto
Al perfilar el arranque y el ciclo de refresco lento de `aos tui` en este repositorio (`dev` @ `692e0e6`, Python 3.10, Windows) se midió:

- `import textual` + `textual.app/widgets`: `683 ms` (`405 + 278 ms`).
- `import dass_aos.tui.app`: `321 ms`.
- `import dass_aos.telemetry`: `184 ms`.
- `collect_telemetry(include_slow=False, include_tokens=False)`: `59 ms`.
- `collect_telemetry(include_slow=True, include_tokens=True)`: `800–966 ms` (1ª llamada), `492 ms` (2ª llamada).

El cuello de botella principal no es la biblioteca estándar de Python en sí, sino trabajo redundante dentro de `doctor.collect_findings()` (`427 ms`, 53 % del total): `sync.get_available_skills()` se invocaba `7×` (`344×` `_glob_matches_pruned` = `402 ms`) y `native_source_hash()` se invocaba `4×` (`234 ms`). Además, en repositorios con historiales JSONL grandes (decenas o cientos de MB), `json.loads()` en `dass_aos/telemetry.py` se vuelve un coste relevante en el escaneo incremental de tokens.

Por `ADR-010`, el núcleo de `dass-aos` mantiene cero dependencias externas obligatorias y compatibilidad con Python `>=3.8`.

## Decisión
1. **Caché por pasada (stdlib, sin estado global mutable)** en `doctor.collect_findings()`:
   - Se calculan como máximo una vez por llamada: `available_skills`, `available_agents`, `source_hash` y `native_status`.
   - `build_managed_block()`, `native_source_hash()` y `native_status()` aceptan parámetros keyword-only opcionales para reutilizar valores precomputados sin romper ningún llamador existente.
   - Las funciones públicas `check_*` siguen aceptando únicamente `project_root`.
2. **`orjson>=3.9` como dependencia opcional**:
   - Se declara en `pyproject.toml` bajo el extra `tui` (junto a `textual>=0.70`) y un extra dedicado `fast = ["orjson>=3.9"]` para quien use CLI/telemetría sin TUI.
   - `dass_aos/telemetry.py` expone `_json_loads(data)` usando `orjson.loads` cuando está instalado y cayendo de forma transparente a `json.loads` (incluyendo manejo seguro de bytes UTF-8 inválidos con `errors="replace"` y errores `json.JSONDecodeError`/`ValueError`).
   - El núcleo de `dass-aos` continúa funcionando al 100 % sin `orjson`.

## Consecuencias
- **Positivas**: Reduce ~400–500 ms en el refresh lento de la TUI sin nuevas dependencias obligatorias; acelera el parseo JSON/JSONL cuando `orjson` está instalado; mantiene cero estado global cacheado que pudiera quedar obsoleto.
- **Negativas / Trade-offs**: Un helper `_json_loads` adicional y parámetros internos opcionales en `sync.py`/`manifest.py`; si `orjson` no está instalado en un entorno concreto (p. ej. Python 3.8 sin wheel precompilado), se usa stdlib `json` sin error.

## Condiciones de Revocación
Se revisará si `dass-aos` cambia su versión mínima de Python o sustituye la arquitectura de telemetría local basada en JSONL.
