#!/usr/bin/env python3
# DASS-AOS-GENERATED: no editar; overrides propios en un script separado
"""Contract-driven API smoke test runner (pure stdlib, zero mandatory dependencies).

Supports:
- Legacy mode (no `--contract_path`): checks `GET <base_url>/health` for HTTP 2xx.
- Scenario manifest (`.json`, or `.yaml`/`.yml` when PyYAML is available) with `cases`:
  status, headers (sensitive values redacted), required fields, field types, exact values,
  and optional `read_after_write` follow-up GET with `{id}` interpolation.
- OpenAPI JSON (`paths`): derives basic `GET` smoke checks when no explicit `cases` exist.
"""
from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

_MISSING = object()
_SENSITIVE_HEADERS = frozenset({"authorization", "cookie", "set-cookie", "x-api-key", "proxy-authorization"})
_TYPE_CHECKERS = {
    "str": lambda v: isinstance(v, str),
    "string": lambda v: isinstance(v, str),
    "int": lambda v: isinstance(v, int) and not isinstance(v, bool),
    "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
    "float": lambda v: isinstance(v, float) and not isinstance(v, bool),
    "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
    "bool": lambda v: isinstance(v, bool),
    "boolean": lambda v: isinstance(v, bool),
    "list": lambda v: isinstance(v, list),
    "array": lambda v: isinstance(v, list),
    "dict": lambda v: isinstance(v, dict),
    "object": lambda v: isinstance(v, dict),
    "null": lambda v: v is None,
}


def _configure_utf8() -> None:
    for stream in (sys.stdout, sys.stderr):
        if stream and hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def _lookup_path(payload: Any, dotted: str) -> Any:
    current = payload
    for part in dotted.split("."):
        if isinstance(current, dict) and part in current:
            current = current[part]
        elif isinstance(current, list):
            try:
                current = current[int(part)]
            except (ValueError, IndexError):
                return _MISSING
        else:
            return _MISSING
    return current


def _http_call(
    url: str,
    method: str = "GET",
    headers: Optional[Dict[str, str]] = None,
    body: Any = None,
    timeout: float = 5.0,
) -> Tuple[int, Dict[str, str], str]:
    req_headers = dict(headers or {})
    data: Optional[bytes] = None
    if body is not None:
        if isinstance(body, (dict, list)):
            data = json.dumps(body).encode("utf-8")
            req_headers.setdefault("Content-Type", "application/json")
        elif isinstance(body, bytes):
            data = body
        else:
            data = str(body).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=req_headers, method=method.upper())
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            resp_headers = {k.lower(): v for k, v in resp.headers.items()}
            return resp.status, resp_headers, raw
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace") if exc.fp else ""
        resp_headers = {k.lower(): v for k, v in exc.headers.items()} if exc.headers else {}
        return exc.code, resp_headers, raw


def _json_equal(left: Any, right: Any) -> bool:
    if isinstance(left, bool) != isinstance(right, bool):
        return False
    if isinstance(left, dict) and isinstance(right, dict):
        return left.keys() == right.keys() and all(_json_equal(left[k], right[k]) for k in left)
    if isinstance(left, list) and isinstance(right, list):
        return len(left) == len(right) and all(_json_equal(a, b) for a, b in zip(left, right))
    return left == right


def _validate_response(
    case: Dict[str, Any],
    http_status: int,
    resp_headers: Dict[str, str],
    raw_body: str,
) -> Tuple[List[str], Any]:
    errors: List[str] = []
    expect_raw = case.get("expect_status", [200])
    if isinstance(expect_raw, int) and not isinstance(expect_raw, bool):
        expected_statuses: List[int] = [expect_raw]
    elif isinstance(expect_raw, list) and expect_raw and all(isinstance(c, int) and not isinstance(c, bool) for c in expect_raw):
        expected_statuses = list(expect_raw)
    else:
        expected_statuses = []
        errors.append(f"expect_status inválido: {expect_raw!r} (usa int o lista no vacía de ints)")
    if expected_statuses and http_status not in expected_statuses:
        errors.append(f"HTTP {http_status} no está en {expected_statuses}")

    for hname, hval in (case.get("expect_headers") or {}).items():
        key = hname.lower()
        actual = resp_headers.get(key)
        if actual is None:
            errors.append(f"falta header requerido '{key}'")
        elif hval != "*" and str(hval).lower() not in actual.lower():
            shown = "<redacted>" if key in _SENSITIVE_HEADERS else repr(actual)
            exp_shown = "<redacted>" if key in _SENSITIVE_HEADERS else repr(hval)
            errors.append(f"header '{key}' no contiene {exp_shown} (valor: {shown})")

    parsed: Any = None
    needs_json = any(case.get(k) for k in ("required_fields", "field_types", "expect_equals", "read_after_write"))
    if raw_body.strip():
        try:
            parsed = json.loads(raw_body)
        except ValueError as exc:
            if needs_json:
                errors.append(f"respuesta JSON inválida: {exc}")
    elif needs_json:
        errors.append("respuesta vacía cuando se esperaban campos JSON")

    for field in case.get("required_fields") or []:
        if _lookup_path(parsed, field) is _MISSING:
            errors.append(f"falta campo requerido '{field}'")

    for field, expected_type in (case.get("field_types") or {}).items():
        val = _lookup_path(parsed, field)
        if val is _MISSING:
            continue
        checker = _TYPE_CHECKERS.get(str(expected_type).lower())
        if checker is None:
            errors.append(f"tipo declarado desconocido para '{field}': {expected_type}")
        elif not checker(val):
            errors.append(f"campo '{field}' tiene tipo {type(val).__name__}, se esperaba {expected_type}")

    for field, expected_val in (case.get("expect_equals") or {}).items():
        val = _lookup_path(parsed, field)
        if val is _MISSING or not _json_equal(val, expected_val):
            errors.append(f"campo '{field}' vale {val!r}, se esperaba {expected_val!r}")

    return errors, parsed


def _load_cases(contract_path: Path) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Return `(cases, skipped_items)` from a scenario manifest or OpenAPI JSON."""
    raw = contract_path.read_text(encoding="utf-8")
    suffix = contract_path.suffix.lower()
    if suffix == ".json":
        doc = json.loads(raw)
    elif suffix in (".yaml", ".yml"):
        try:
            import yaml  # type: ignore[import-not-found]
        except ImportError:
            return [], [{
                "name": contract_path.name,
                "status": "skipped",
                "reason": "YAML requiere PyYAML o un manifiesto .scenarios.json (stdlib pura)",
            }]
        doc = yaml.safe_load(raw)
    else:
        doc = json.loads(raw)

    if not isinstance(doc, dict):
        raise ValueError("el contrato debe ser un objeto JSON/YAML")

    if isinstance(doc.get("cases"), list):
        return doc["cases"], []

    # Minimal OpenAPI paths extraction for parameterless GET smoke checks
    cases: List[Dict[str, Any]] = []
    skipped: List[Dict[str, Any]] = []
    paths = doc.get("paths")
    if isinstance(paths, dict):
        for route, ops in paths.items():
            if not isinstance(ops, dict):
                continue
            if "{" in route:
                skipped.append({"name": route, "status": "skipped", "reason": "ruta parametrizada sin fixture"})
                continue
            get_op = ops.get("get")
            if isinstance(get_op, dict):
                responses = get_op.get("responses") or {}
                codes = [int(c) for c in responses.keys() if str(c).isdigit() and 200 <= int(c) < 300]
                cases.append({
                    "name": f"GET {route}",
                    "kind": "happy",
                    "method": "GET",
                    "path": route,
                    "expect_status": codes or [200],
                })
    return cases, skipped


def _run_case(base_url: str, case: Dict[str, Any], timeout: float) -> Dict[str, Any]:
    name = str(case.get("name") or f"{case.get('method', 'GET')} {case.get('path', '/')}")
    kind = str(case.get("kind") or "scenario")
    method = str(case.get("method") or "GET").upper()
    path = "/" + str(case.get("path") or "/").lstrip("/")
    url = base_url.rstrip("/") + path

    try:
        http_status, resp_headers, raw_body = _http_call(
            url,
            method=method,
            headers=case.get("headers"),
            body=case.get("body"),
            timeout=timeout,
        )
    except Exception as exc:
        return {"name": name, "kind": kind, "endpoint": path, "status": "failed", "errors": [str(exc)]}

    errors, parsed = _validate_response(case, http_status, resp_headers, raw_body)

    follow_up = case.get("read_after_write")
    if not errors and isinstance(follow_up, dict):
        id_key = str(follow_up.get("id_field") or "id")
        item_id = _lookup_path(parsed, id_key)
        if item_id is _MISSING or isinstance(item_id, bool) or not isinstance(item_id, (str, int)):
            errors.append(f"read_after_write: '{id_key}' ausente o no escalar ({item_id!r})")
        else:
            safe_id = urllib.parse.quote(str(item_id), safe="")
            f_path = "/" + str(follow_up.get("path") or "").replace("{id}", safe_id).lstrip("/")
            f_url = base_url.rstrip("/") + f_path
            try:
                f_status, f_headers, f_body = _http_call(
                    f_url,
                    method=str(follow_up.get("method") or "GET").upper(),
                    headers=follow_up.get("headers") or case.get("headers"),
                    timeout=timeout,
                )
                f_errors, _ = _validate_response(follow_up, f_status, f_headers, f_body)
                errors.extend(f"read_after_write: {e}" for e in f_errors)
            except Exception as exc:
                errors.append(f"read_after_write: {exc}")

    return {
        "name": name,
        "kind": kind,
        "endpoint": path,
        "http_status": http_status,
        "status": "passed" if not errors else "failed",
        "errors": errors,
    }


def run_suite(base_url: str, contract_path: Optional[str] = None, timeout: float = 5.0) -> Dict[str, Any]:
    """Execute smoke/contract cases against `base_url` and return a structured JSON report."""
    results: List[Dict[str, Any]] = []
    if not contract_path:
        health = {
            "name": "health",
            "kind": "health",
            "method": "GET",
            "path": "/health",
            "expect_status": list(range(200, 300)),
        }
        results.append(_run_case(base_url, health, timeout=timeout))
    else:
        cpath = Path(contract_path)
        try:
            cases, skipped = _load_cases(cpath)
        except Exception as exc:
            results.append({
                "name": cpath.name,
                "kind": "contract",
                "endpoint": str(cpath),
                "status": "error",
                "errors": [str(exc)],
            })
        else:
            results.extend(skipped)
            if not cases and not skipped:
                results.append({
                    "name": cpath.name,
                    "kind": "contract",
                    "endpoint": str(cpath),
                    "status": "skipped",
                    "reason": "el contrato no define casos ni rutas GET sin parámetros",
                })
            for case in cases:
                results.append(_run_case(base_url, case, timeout=timeout))

    summary = {
        "total": len(results),
        "passed": sum(1 for r in results if r["status"] == "passed"),
        "failed": sum(1 for r in results if r["status"] in ("failed", "error")),
        "skipped": sum(1 for r in results if r["status"] == "skipped"),
    }
    return {"summary": summary, "results": results}


def main(argv: Optional[List[str]] = None) -> int:
    _configure_utf8()
    parser = argparse.ArgumentParser()
    parser.add_argument("--base_url", required=True)
    parser.add_argument("--contract_path", default="")
    parser.add_argument("--timeout", type=float, default=5.0)
    args = parser.parse_args(argv)

    report = run_suite(args.base_url, contract_path=args.contract_path or None, timeout=args.timeout)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["summary"]["failed"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
