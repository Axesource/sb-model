"""Print the Data API's own description of the endpoints we use: parameters and the fields each row carries."""
from __future__ import annotations

import json

from .client import PolymarketClient

PATHS = ("/v2/activity", "/v2/positions", "/v2/trades", "/v2/user-stats", "/v2/leaderboard", "/v2/prices-history")


def _deref(spec: dict, obj, depth: int = 0):
    while isinstance(obj, dict) and "$ref" in obj and depth < 20:
        node = spec
        for part in obj["$ref"].lstrip("#/").split("/"):
            node = node.get(part, {})
        obj, depth = node, depth + 1
    return obj


def _fields(spec: dict, schema, depth: int = 0) -> dict:
    """Field names of a list response's rows (or of the object itself)."""
    schema = _deref(spec, schema)
    if not isinstance(schema, dict) or depth > 4:
        return {}
    for key in ("allOf", "anyOf", "oneOf"):
        if key in schema:
            out = {}
            for s in schema[key]:
                out.update(_fields(spec, s, depth + 1))
            return out
    if schema.get("type") == "array":
        return _fields(spec, schema.get("items"), depth + 1)
    props = schema.get("properties") or {}
    if "data" in props:
        return _fields(spec, props["data"], depth + 1)
    return {k: (_deref(spec, v).get("type"), (_deref(spec, v).get("description") or "")[:70]) for k, v in props.items()}


def apispec(client: PolymarketClient) -> None:
    spec = client.data("/v2/openapi.json")
    print("paths:", sorted(spec.get("paths", {})))
    for path in PATHS:
        for method, op in (spec.get("paths", {}).get(path) or {}).items():
            if not isinstance(op, dict):
                continue
            print(f"== {method.upper()} {path}")
            for prm in op.get("parameters", []):
                prm = _deref(spec, prm)
                sch = _deref(spec, prm.get("schema") or {})
                print("  param", json.dumps({
                    "name": prm.get("name"), "in": prm.get("in"), "type": sch.get("type"),
                    "enum": sch.get("enum") or (_deref(spec, sch.get("items") or {}) or {}).get("enum"),
                    "max": sch.get("maximum"), "default": sch.get("default"),
                    "desc": (prm.get("description") or "")[:120]}))
            ok = (op.get("responses") or {}).get("200") or {}
            schema = (((_deref(spec, ok).get("content") or {}).get("application/json") or {}).get("schema"))
            for name, (typ, desc) in _fields(spec, schema).items():
                print(f"  field {name} ({typ}) {desc}")
