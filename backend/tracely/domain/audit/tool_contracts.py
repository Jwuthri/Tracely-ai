"""Bounded comparison of inline tool input declarations. No schema resolution or I/O."""

import json
import math
import re

NAME = re.compile(r"[A-Za-z0-9_.-]{1,100}")
METHODS = {"get", "post", "put", "patch", "delete"}
TYPES = {"string", "number", "integer", "boolean", "object", "array", "null"}


def require(condition):
    if not condition:
        raise ValueError(
            "Use inline OpenAPI, MCP, OpenAI or Studio JSON with unique tool and field names."
        )


def fields(schema):
    require(isinstance(schema, dict) and schema.get("type", "object") == "object")
    props = schema.get("properties", {})
    required = schema.get("required", [])
    require(isinstance(props, dict) and isinstance(required, list) and len(props) <= 64)
    require(all(isinstance(n, str) and n in props for n in required))
    for name, prop in props.items():
        require(NAME.fullmatch(name) and isinstance(prop, dict) and prop.get("type") in TYPES)
    return props, set(required)


def inline(raw):
    def unique(items):
        obj = dict(items)
        require(len(items) == len(obj) and "$ref" not in obj)
        return obj

    def invalid(_):
        raise ValueError("Use finite JSON values.")

    def finite(value):
        number = float(value)
        require(math.isfinite(number))
        return number

    require(len(raw.encode()) <= 100000)
    doc = json.loads(raw, object_pairs_hook=unique, parse_constant=invalid, parse_float=finite)
    require(isinstance(doc, (dict, list)))
    return doc


def operations(doc):
    require(isinstance(doc["paths"], dict) and len(doc["paths"]) <= 50)
    for path, item in doc["paths"].items():
        require(isinstance(item, dict))
        for method, op in item.items():
            if method not in METHODS:
                require(
                    method in {"parameters", "summary", "description", "servers"}
                    or method.startswith("x-")
                )
                continue
            body = op.get("requestBody", {})
            content = body.get("content", {})
            require(not body or set(content) == {"application/json"})
            schema = content["application/json"]["schema"] if body else {}
            props, required = fields(schema)
            params = {}
            for p in item.get("parameters", []) + op.get("parameters", []):
                require(p["in"] in {"path", "query", "header", "cookie"})
                params[(p["in"], p["name"])] = p
            locations = {}
            for (location, name), p in params.items():
                require(name not in props)
                props[name] = p["schema"]
                locations[name] = location
                if p.get("required") or location == "path":
                    required.add(name)
            yield {
                "name": op["operationId"],
                "parameters": {
                    **schema,
                    "type": "object",
                    "properties": props,
                    "required": sorted(required),
                },
                "transport": [method, path, bool(body.get("required"))],
                "locations": locations,
                "security": op.get("security", doc.get("security")),
                "x-permissions": op.get(
                    "x-permissions", item.get("x-permissions", doc.get("x-permissions"))
                ),
                "permissions": op.get("permissions"),
            }


def parse(raw):
    doc = inline(raw)
    root = doc if isinstance(doc, dict) else {}
    items = root.get("result", root).get("tools", doc if isinstance(doc, list) else [doc])
    if "paths" in root:
        items = list(operations(root))
    require(isinstance(items, list) and 0 < len(items) <= 50)
    tools = {}
    for item in items:
        declaration = item.get("function", item)
        name = declaration["name"]
        require(NAME.fullmatch(name) and name not in tools)
        schema = declaration.get("parameters", item.get("inputSchema"))
        fields(schema)
        rule = root.get("rules", {}).get(name, {})
        tools[name] = {
            "schema": schema,
            "transport": item.get("transport"),
            "locations": item.get("locations", {}),
            "access": [
                root.get("components", {}).get("securitySchemes"),
                root.get("permissions"),
                item.get("security"),
                item.get("x-permissions"),
                item.get("permissions"),
                item.get("annotations"),
                item.get("_meta", {}).get("securitySchemes"),
                rule.get("allow"),
                rule.get("when"),
                rule.get("write"),
                rule.get("key"),
            ],
        }
    return tools


def changes(left, right):
    if not left:
        return ["Tool added"], False
    if not right:
        return ["Tool removed"], True
    risks = []
    notes = []
    if left["access"] != right["access"]:
        risks.append("Permissions or write rules changed")
    if left["transport"] != right["transport"]:
        risks.append("Method, route or body requirement changed")
    before, old = fields(left["schema"])
    after, new = fields(right["schema"])
    for name in sorted(before.keys() | after.keys()):
        a, b = before.get(name), after.get(name)
        if b is None:
            risks.append(f"{name} removed")
            continue
        if name in new - old:
            risks.append(f"{name} now required")
        elif name in old - new:
            notes.append(f"{name} now optional")
        if a is None:
            if name not in new:
                notes.append(f"{name} added (optional)")
        elif a["type"] != b["type"]:
            risks.append(f"{name} changed from {a['type']} to {b['type']}")
        elif a != b or left["locations"].get(name) != right["locations"].get(name):
            risks.append(f"{name} declaration or location changed")

    def options(tool):
        return {k: v for k, v in tool["schema"].items() if k not in {"properties", "required"}}

    if options(left) != options(right):
        risks.append("Input schema options changed")
    return risks + notes, bool(risks)


def compare(baseline, candidate):
    old, new = parse(baseline), parse(candidate)
    rows = []
    for name in sorted(old.keys() | new.keys()):
        details, block = changes(old.get(name), new.get(name))
        if details:
            rows.append(dict(tool=name, details=details, blocking=block, removed=name not in new))
    rows.sort(key=lambda r: not r["blocking"])
    return dict(
        blocking=any(row["blocking"] for row in rows),
        changes=rows,
        baseline=len(old),
        candidate=len(new),
    )
