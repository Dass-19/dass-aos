---
id: 202610031417
type: skill-spec
status: evergreen
cost: on-demand
name: "api-smoke-test"
description: "Verifica endpoints críticos según los contratos HTTP declarados en .aos/contracts/http/."
runtime: python
applies_when: [".aos/contracts/http/*"]
entrypoint: ".aos/skills/bin/run_smoke_test.py"
inputs:
  - name: base_url
    type: string
    required: true
  - name: contract_path
    type: string
    required: false
outputs:
  format: "json | exit-code"
created: 2026-10-03
updated: 2026-10-05
---

<!-- DASS-AOS-GENERATED: no editar; agregados del proyecto en api-smoke-test.local.md -->

# Skill: api-smoke-test

> Verifica endpoints críticos y reglas de negocio según los contratos HTTP o manifiestos de escenarios declarados en `.aos/contracts/http/`. Stdlib pura; redacta cabeceras sensibles (`Authorization`, `Cookie`, `Set-Cookie`, `X-Api-Key`).

## Comando
```bash
# Modo legacy (/health)
python .aos/skills/bin/run_smoke_test.py --base_url "http://localhost:8000"

# Modo escenarios / contrato JSON (o YAML si PyYAML está instalado)
python .aos/skills/bin/run_smoke_test.py --base_url "http://localhost:8000" --contract_path ".aos/contracts/http/items.scenarios.json"
```

## Formato de manifiesto de escenarios (`.scenarios.json`)
```json
{
  "cases": [
    {
      "name": "create_and_read_item",
      "kind": "happy",
      "method": "POST",
      "path": "/api/items",
      "body": {"name": "café"},
      "expect_status": 201,
      "required_fields": ["id", "name"],
      "field_types": {"id": "str", "name": "str"},
      "expect_equals": {"name": "café"},
      "read_after_write": {"path": "/api/items/{id}", "expect_status": 200}
    },
    {
      "name": "reject_blank_name",
      "kind": "validation_error",
      "method": "POST",
      "path": "/api/items",
      "body": {"name": ""},
      "expect_status": [400, 422]
    }
  ]
}
```
Tipos soportados en `field_types`: `str`, `int`, `float`, `number`, `bool`, `list`, `dict`, `null`. Salida JSON: `summary` (`total`, `passed`, `failed`, `skipped`) y `results`; exit code `0` si `failed == 0`.
