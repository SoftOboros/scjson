"""
Agent Name: payload-vector-search

Part of the scjson project.
Developed by Softoboros Technology Inc.
Licensed under the BSD 1-Clause License.

Enumerate payload obligations and bounded input proposals without executing a chart.
"""
from __future__ import annotations

import ast
import json
from collections import defaultdict
from dataclasses import dataclass

from scjson.context import HOST_PROCESSOR_TYPES
from scjson.ecmascript_normalizer import normalize
from scjson.payload_policy import expression_sites, payload_sites


def encode(value):
    """Preserve object insertion order, including during candidate deduplication."""
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def site_id(path, kind, index=0):
    """Address one occurrence within the chart bound by the manifest."""
    return "".join(f"/{key}/{i}" for key, i in path) + f"/{kind}/{index}"


def _segments(token):
    node = ast.parse(token, mode="eval").body
    parts = []
    while isinstance(node, (ast.Attribute, ast.Subscript)):
        key = node.attr if isinstance(node, ast.Attribute) else ast.literal_eval(node.slice)
        if isinstance(node, ast.Attribute) and hasattr(dict, key):
            raise ValueError("Ambiguous mapping attribute, use a quoted key")
        if type(key) not in (str, int) or isinstance(key, int) and abs(key) > 128:
            raise ValueError("Expected a literal field or bounded integer index")
        parts.append(key)
        node = node.value
    if not isinstance(node, ast.Name) or node.id != "_event" or parts[-1:] != ["data"]:
        raise ValueError("Unknown event path")
    return tuple(reversed(parts[:-1]))


def _put(root, segments, value):
    if not segments:
        return value
    key, *tail = segments
    if isinstance(key, int):
        result = list(root) if isinstance(root, list) else []
        size = key + 1 if key >= 0 else -key
        result.extend([None] * max(0, size - len(result)))
    else:
        result = dict(root) if isinstance(root, dict) else {}
        result.setdefault(key, None)
    result[key] = _put(result[key], tail, value)
    return result


def _values(paths, literals):
    # Same-kind pairs, heterogeneous pairs, empty containers and observable key order.
    values = [3, 0, -1, False, True, "z", "", None, [], [1, 2], {},
              {"a": 1, "b": 2}, {"b": 2, "a": 1}, *literals]
    yield None
    yield {}
    for value in values:
        data = None
        for path in sorted(paths, key=len):
            data = _put(data, path, value)
        yield data
    # Vary one complete read at a time against a usable base. This reaches
    # short-circuited operands without a Cartesian product across all keys.
    for path in paths:
        base = None
        for other in paths:
            if other != path:
                base = _put(base, other, 1)
        yield base
        for value in values:
            yield _put(base, path, value)
        for depth in range(1, len(path)):
            yield _put(base, path[:depth], None)
            yield _put(base, path[:depth], [])


@dataclass
class Inventory:
    """Static obligations, diagnostics and distinct stimuli for the owning chart."""

    sites: dict
    unreadable: list
    events: list
    reduced: bool


def _value_fields(nodes, ecma):
    # The downstream generator decides admission. Here, find the transitive
    # inputs of payload assignments without treating every counter as payload.
    fields = set()
    dependencies = defaultdict(set)
    for path, node in nodes.items():
        if not path or path[-1][0] != "assign" or not node.expr:
            continue
        try:
            tree = ast.parse((normalize(node.expr) if ecma else node.expr).strip(), mode="eval")
        except (SyntaxError, ValueError):
            continue  # The main discovery pass diagnoses unreadable expressions.
        for part in ast.walk(tree):
            if isinstance(part, ast.Name):
                dependencies[node.location].add(part.id)
            if (isinstance(part, ast.Constant) and type(part.value) not in (int, float)
                    or isinstance(part, (ast.List, ast.Dict))):
                fields.add(node.location)
    while True:
        more = {name for name, deps in dependencies.items() if deps & (fields | {"_event"})}
        if more <= fields:
            return fields
        fields |= more


def discover(doc):
    """Discover typed payload sites by model path, keeping invoked machines separate."""
    nodes = dict(payload_sites(doc))
    ecma = doc.datamodel_attribute == "ecmascript"
    fields = _value_fields(nodes, ecma)
    sites, unreadable = {}, []
    names, reads, literals = {}, defaultdict(dict), defaultdict(list)
    owners = {}
    reduced = False
    for path, node in nodes.items():
        if not path:
            continue
        tag = path[-1][0]
        reduced |= tag in ("invoke", "parallel")
        if tag == "transition" and node.event:
            selected = []
            for name in node.event.split():
                if name == "*" or name.startswith(("done.", "error.")) or name == "error":
                    continue
                name = name.removesuffix(".*")
                names[name] = None
                selected.append(name)
            owners[path] = selected
        if tag == "send" and (node.param or node.namelist or node.content):
            if node.typeexpr is not None:
                unreadable.append(f"{site_id(path, 'send')}: dynamic processor")
            elif node.type_value in HOST_PROCESSOR_TYPES:
                sites[site_id(path, "send")] = node.event or node.eventexpr or "host"
        if tag not in ("transition", "assign", "param", "content", "if_value", "elseif"):
            continue
        kind = "cond" if tag in ("transition", "if_value", "elseif") else "expr"
        expr = getattr(node, kind, None)
        if not expr:
            continue
        address = site_id(path, kind)
        try:
            tree = ast.parse((normalize(expr) if ecma else expr).strip(), mode="eval")
            references = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
            if not references.intersection(fields | {"_event"}):
                continue
            parts = expression_sites(expr, ecma)
            if not references.intersection(fields) and not any(k == "read" for k, _, _ in parts):
                continue
            sites[address] = expr
            triggers = next((owners[path[:i]] for i in range(len(path), 0, -1)
                             if path[:i] in owners), [None])
            for category, index, token in parts:
                sites[site_id(path, category, index)] = token
                if category == "read":
                    segments = _segments(token)
                    for event in triggers:
                        reads[event][segments] = None
            for n in ast.walk(tree):
                if isinstance(n, ast.Constant) and type(n.value) in (str, int, float):
                    hints = [n.value]
                    if not isinstance(n.value, str):
                        hints += [n.value - 1, n.value + 1]
                    for event in triggers:
                        literals[event].extend(hints)
        except (SyntaxError, ValueError, TypeError) as error:
            unreadable.append(f"{address}: {error}")

    distinct = {}
    for name in names:
        event = {"event": name}
        distinct[encode(event)] = event
        paths = list(reads[name] | reads[None])
        if paths:
            for value in _values(paths, literals[name] + literals[None]):
                item = dict(event, data=value)
                distinct[encode(item)] = item
    return Inventory(sites, unreadable, list(distinct.values()), reduced)
