---
title: Rutas cortas 8.3 de Windows no coinciden con Path.resolve()
severity: medium
status: resuelta
tags: [gotcha, windows, paths, telemetry]
created: 2026-12-11
---

# Rutas cortas 8.3 de Windows no coinciden con Path.resolve()

## Síntoma
En Windows, con un usuario cuyo nombre tiene espacios (`C:\Users\H P`), fallaban 3 tests de `test_telemetry`: no se encontraban sesiones de Claude Code y los `touched_files` salían absolutos en lugar de relativos al proyecto. En CI con Linux todo pasaba.

## Causa raíz
`tempfile` y `%TEMP%` devuelven la forma corta 8.3 (`C:\Users\HP12D5~1\...`). `collect_telemetry` hace `project_root.resolve()`, que la expande a la forma larga (`C:\Users\H P\...`). `normcase`/`normpath` no expanden nombres 8.3, así que la comparación de prefijos fallaba aunque ambas rutas apuntan al mismo directorio.

## Solución
`_expand_short_path()` en `dass_aos/telemetry.py`: si estamos en `nt` y la ruta contiene `~`, se pasa por `os.path.realpath` (con caché). Se aplica en `_normalize_path_str` y `_relativize_project_path`.

## Regla
Al comparar rutas en Windows, normaliza **los dos lados** con la misma función, incluida la expansión 8.3. Nunca compares una ruta `resolve()`ada con otra sin resolver.
