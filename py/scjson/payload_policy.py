"""
Agent Name: reference-payload-policy

Part of the scjson project.
Developed by Softoboros Technology Inc.
Licensed under the BSD 1-Clause License.

Per-document payload reference policy and optional occurrence observations.
See docs/payload-policy.md for the admitted subset and compatibility rules.
"""
from __future__ import annotations

import ast
import hashlib
import json
import math
from dataclasses import dataclass
from decimal import Decimal
from functools import lru_cache
from typing import Any, Callable, Iterable, Iterator, Mapping

from pydantic import BaseModel

from .ecmascript_normalizer import normalize
from .pydantic import Scxml

ModelPath = tuple[tuple[str, int], ...]
PayloadObserver = Callable[[dict[str, Any]], None]


def payload_sites(doc: BaseModel, path: ModelPath = ()) -> Iterator[tuple[ModelPath, BaseModel]]:
    """Yield model occurrences, excluding separately invoked charts."""
    yield path, doc
    for key in type(doc).model_fields:
        value = getattr(doc, key)
        for index, item in enumerate(value if isinstance(value, list) else [value]):
            if isinstance(item, BaseModel) and not isinstance(item, Scxml):
                yield from payload_sites(item, path + ((key, index),))


def chart_digest(doc: BaseModel) -> str:
    """Hash the parsed model, retaining observable mapping order."""
    data = doc.model_dump(mode="json")
    wire = json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(wire.encode()).hexdigest()


@dataclass(frozen=True)
class PayloadPolicy:
    """Explicit host payload semantics bound to one model and field analysis."""

    chart_digest: str
    numeric_fields: frozenset[ModelPath] = frozenset()

    @classmethod
    def for_doc(cls, doc: BaseModel, numeric_fields: Iterable[ModelPath] = ()) -> PayloadPolicy:
        """Bind checked destinations by declaration rather than unqualified name."""
        policy = cls(chart_digest(doc), frozenset(numeric_fields))
        policy.validate(doc)
        return policy

    def validate(self, doc: BaseModel) -> None:
        """Reject stale field maps before any entry action is evaluated."""
        if self.chart_digest != chart_digest(doc):
            raise ValueError("Payload policy chart digest mismatch")
        fields = {path for path, node in payload_sites(doc)
                  if path and path[-1][0] == "data" and getattr(node, "id", None)}
        if not self.numeric_fields <= fields:
            raise ValueError("Unknown numeric field declaration")


def binary64(value: Any) -> Any:
    """Project JSON values onto binary64 without treating booleans as numbers."""
    if type(value) in (int, float):
        return float(value)
    if isinstance(value, list):
        return [binary64(item) for item in value]
    if isinstance(value, dict):
        return type(value)((key, binary64(item)) for key, item in value.items())
    return value


def _text(value: Any) -> str:
    # The ECMAScript normalizer inserts str() for literal concatenation.
    # Keep Python repr for nested strings and containers while using the
    # same numeric digits at all depths.
    def item_text(item: Any) -> str:
        return repr(item) if isinstance(item, str) else _text(item)

    if isinstance(value, list):
        return "[" + ", ".join(map(item_text, value)) + "]"
    if isinstance(value, dict):
        return "{" + ", ".join(f"{k!r}: {item_text(v)}" for k, v in value.items()) + "}"
    if type(value) is float and value.is_integer() and abs(value) < 1e21:
        return str(int(value)) if abs(value) < 2**53 else format(Decimal(str(value)), "f")
    return str(value)


def _snapshot(value: Any) -> Any:
    if isinstance(value, dict):
        return {key: _snapshot(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_snapshot(item) for item in value]
    if type(value) is float and not math.isfinite(value):
        return None
    return value if type(value) in (str, bool, int, float) else None


_SYMBOLS = {
    ast.Add: "+", ast.Sub: "-", ast.Mult: "*", ast.Div: "/", ast.Mod: "%",
    ast.And: "and", ast.Or: "or", ast.Not: "not", ast.USub: "-", ast.UAdd: "+",
    ast.Eq: "==", ast.NotEq: "!=", ast.Lt: "<", ast.LtE: "<=",
    ast.Gt: ">", ast.GtE: ">=", ast.In: "in", ast.NotIn: "not in",
}


def _read(node: ast.AST) -> bool:
    while isinstance(node, (ast.Attribute, ast.Subscript)):
        if isinstance(node.value, ast.Name) and node.value.id == "_event":
            return (isinstance(node, ast.Attribute) and node.attr == "data") or (
                isinstance(node, ast.Subscript) and isinstance(node.slice, ast.Constant)
                and node.slice.value == "data"
            )
        node = node.value
    return False


class _Expressions(ast.NodeTransformer):
    """Wrap evaluated operands in place, preserving order and short circuits."""

    def __init__(self, helper: str):
        self.helper = helper
        self.sites: list[tuple[str, int, str]] = []
        self.counts = {"operator": 0, "read": 0}

    def _call(self, op: str, index: int, *args: ast.expr) -> ast.Call:
        return ast.Call(ast.Name(self.helper, ast.Load()),
                        [ast.Constant(op), ast.Constant(index), *args], [])

    def _site(self, kind: str, token: str) -> int:
        index = self.counts[kind]
        self.sites.append((kind, index, token))
        self.counts[kind] += 1
        return index

    def visit(self, node: ast.AST) -> ast.AST:
        if _read(node):
            # One occurrence for the entire path, including constant indices.
            index = self._site("read", ast.unparse(node))
            return self._call("read", index, self._call("begin", index), node)
        if isinstance(node, ast.Constant) and type(node.value) is int:
            return ast.Constant(float(node.value))
        if isinstance(node, ast.Subscript):
            node.value = self.visit(node.value)
            return node  # preserve integer indices
        if isinstance(node, ast.Compare):
            if len(node.ops) != 1:
                raise ValueError("Chained comparisons are outside payload expressions")
            op, args = node.ops[0], [node.left, node.comparators[0]]
        elif isinstance(node, ast.BinOp):
            op, args = node.op, [node.left, node.right]
        elif isinstance(node, ast.BoolOp):
            # Python collapses "a and b and c" into one BoolOp. Nest the
            # remaining tests so no later operator is credited after a skip.
            op, args = node.op, node.values
            if len(args) > 2:
                args = [args[0], ast.BoolOp(op, args[1:])]
        elif isinstance(node, ast.UnaryOp):
            op, args = node.op, [node.operand]
        else:
            return self.generic_visit(node)
        index = self._site("operator", _SYMBOLS.get(type(op), type(op).__name__))
        wrapped = [self._call("arg", index, self.visit(arg)) for arg in args]
        if isinstance(node, ast.Compare):
            node.left, node.comparators = wrapped[0], wrapped[1:]
        elif isinstance(node, ast.BinOp):
            node.left, node.right = wrapped
        elif isinstance(node, ast.BoolOp):
            node.values = wrapped
        else:
            node.operand = wrapped[0]
        return self._call("operator", index, node)


@lru_cache(maxsize=512)
def _instrument(expression: str):
    tree = ast.parse(expression.strip(), mode="eval")
    helper = "_payload_observe"
    names = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)}
    while helper in names:
        helper += "_"
    walker = _Expressions(helper)
    prepared = walker.visit(tree)
    return ast.unparse(prepared), helper, tuple(walker.sites)


def expression_sites(expr: str, ecmascript: bool = False) -> tuple[tuple[str, int, str], ...]:
    """Return (kind, occurrence, token) for the normalized expression."""
    return _instrument(normalize(expr) if ecmascript else expr)[2]


class PayloadRuntime:
    """Context-local binding of the policy to the engine's model instances."""

    def __init__(self, doc: BaseModel, policy: PayloadPolicy, observer: PayloadObserver | None):
        policy.validate(doc)
        self.policy = policy
        self.paths = {id(node): path for path, node in payload_sites(doc)}
        self.observer = observer

    def observe(self, node: Any, kind: str, value: Any, index: int = 0,
                operands: Iterable[Any] = (), outcome: str = "value") -> None:
        """Record evidence separately from the public interpreter trace."""
        if self.observer is not None and id(node) in self.paths:
            self.observer(dict(path=self.paths[id(node)], kind=kind, value=_snapshot(value),
                               index=index, outcome=outcome, operands=tuple(map(_snapshot, operands))))

    def evaluate(self, node: Any, kind: str, expr: str, env: Mapping[str, Any],
                 evaluate: Callable, ecmascript: bool) -> Any:
        """Run one expression through the existing evaluator exactly once."""
        pending = None
        args: dict[int, list[Any]] = {}

        def record(action: str, index: int, *values: Any):
            nonlocal pending
            if action == "begin":
                pending = index
                return None
            value = values[-1]
            if action == "arg":
                args.setdefault(index, []).append(value)
            elif action == "read":
                if value is None and reads[index] in ("_event.data", "_event['data']"):
                    raise ValueError("Missing event data")
                value = binary64(value)
                pending = None
                self.observe(node, action, value, index)
            else:
                self.observe(node, action, value, index, args.pop(index, []))
            return value

        try:
            code, helper, sites = _instrument(expr)
            reads = [token for category, _, token in sites if category == "read"]
            local = dict(env)
            local[helper] = record
            if ecmascript:
                local.setdefault("str", _text)
            result = binary64(evaluate(code, local))
        except Exception:
            if pending is not None:
                self.observe(node, "read", None, pending, outcome="error")
            for index, values in args.items():
                if len(values) > 1:
                    self.observe(node, "operator", None, index, values, "error")
            self.observe(node, kind, None, outcome="error")
            raise
        self.observe(node, kind, result)
        return result
