---
id: 202610031413
type: skill-spec
status: evergreen
cost: on-demand
name: "memory-refresh"
description: "Refresco de inicio de sesión (aos refresh): gotchas recientes, estado de codebase-memory y siguiente tarea del plan activo."
runtime: python
entrypoint: "aos refresh"
inputs:
  - name: project_root
    type: string
    required: false
  - name: gotchas_limit
    type: integer
    description: "How many recent gotchas to surface (default 5)"
    required: false
outputs:
  format: "markdown | stdout"
created: 2026-10-03
updated: 2026-10-05
---

<!-- DASS-AOS-GENERATED: no editar; agregados del proyecto en memory-refresh.local.md -->

# Skill: memory-refresh

> Ejecutado obligatoriamente al inicio de cada sesión (ver hooks/session-start.md).  
> Consulta el estado de `codebase-memory`, lista los gotchas más recientes, las especificaciones abiertas (PRD/TRD), las últimas lecciones del LEDGER y la siguiente tarea del plan activo.

## Comando
```bash
aos refresh [--gotchas-limit 5]
```

## Higiene de contexto
- Al cambiar a una tarea distinta, prefiere sesión nueva antes que arrastrar contexto irrelevante.
- Ante un intento fallido largo, *rewind* al punto previo con lo aprendido suele rendir mejor que encadenar correcciones sobre el error.
- Si compactas a mitad de tarea, indica qué conservar y qué descartar (p. ej. conserva decisiones y contratos; descarta salidas largas de debug).
