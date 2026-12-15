"""
Agent Name: payload-vector-search

Part of the scjson project.
Developed by Softoboros Technology Inc.
Licensed under the BSD 1-Clause License.

Opt-in payload search, retained witnesses and deterministic replay.
"""
from __future__ import annotations

import hashlib
import json
import math
import time
from collections import defaultdict
from itertools import product

from pathlib import Path

from pydantic import PrivateAttr

from scjson.context import DocumentContext, Scxml, SCXMLDocumentHandler
from scjson.events import Event, InternalEvent
from scjson.payload_policy import PayloadPolicy, chart_digest
from vector_gen import _VectorContext

from .payload_inputs import discover, encode, site_id

_FORMAT = "scjson-payload-v1"


def _load(chart, numeric_fields):
    raw = Path(chart).read_text(encoding="utf-8-sig")
    if raw.lstrip().startswith("<"):
        raw = SCXMLDocumentHandler(fail_on_unknown_properties=True).xml_to_json(raw)
    doc = Scxml.model_validate(DocumentContext._prepare_raw_data(json.loads(raw)))
    if doc.datamodel_attribute not in ("ecmascript", "python"):
        raise ValueError("Payload search requires an explicit Python or ECMAScript model")
    return doc, PayloadPolicy.for_doc(doc, numeric_fields=numeric_fields)


def _kind(value):
    return {bool: "boolean", int: "number", float: "number", str: "string",
            list: "array", dict: "object", type(None): "null"}[type(value)]


def _evidence(observations, sites, step):
    for item in observations:
        key = site_id(item["path"], item["kind"], item["index"])
        if key not in sites:
            continue
        success = item["outcome"] == "value"
        witness = item["kind"] != "read" or (success and item["value"] is not None)
        yield dict(site=key, step=step, outcome=item["outcome"], witness=witness,
                   result=_kind(item["value"]) if success else "error",
                   boolean=item["value"] if type(item["value"]) is bool else None,
                   operands=[_kind(v) for v in item["operands"]])


def _digest(data):
    return hashlib.sha256(data).hexdigest()


class _Unsettled(RuntimeError):
    """An exploratory input did not reach a stable observation point."""


class _SearchContext(_VectorContext):
    _remaining: int = PrivateAttr(default=1024)

    def _execute_transitions(self, evt):
        if not self._remaining:
            raise _Unsettled("No stable state within 1024 transition evaluations")
        self._remaining -= 1
        return super()._execute_transitions(evt)


def _run(doc, policy, sites, tape, *, observe=True, inject=False):
    seen = []
    ctx = _SearchContext.from_doc(doc.model_copy(deep=True), execution_mode="strict",
                                  payload_policy=policy, payload_observer=seen.append if observe else None)
    emitted, history, records = [], [], []

    def settle():
        queues = []
        while ctx.events._q:
            event = ctx.events.pop()
            queues.append(["internal" if isinstance(event, InternalEvent) else "external", event.name])
            ctx.trace_step(event)
        ctx._remaining = 1024
        records.extend(_evidence(seen, sites, len(emitted)))
        seen.clear()
        history.append(dict(configuration=sorted(ctx._filter_states(ctx.configuration)),
                            data=json.loads(encode(ctx.data_model)), queues=queues,
                            outbox=[[e.name, e.data] for e in ctx.take_host_outbox()]))

    def advance():
        if inject and ctx.delayed_events:
            delay = max(0.0, min(due for due, _ in ctx.delayed_events) - ctx._timer_now) + 1e-6
            emitted.append({"advance_time": delay})
            ctx.advance_time(delay)
            settle()

    settle()
    advance()
    for item in tape:
        if not isinstance(item, dict):
            raise ValueError("Expected an event envelope")
        emitted.append(item)
        if set(item) == {"advance_time"}:
            seconds = item["advance_time"]
            if type(seconds) not in (float, int) or not math.isfinite(seconds) or seconds <= 0:
                raise ValueError("Invalid advance_time")
            ctx.advance_time(seconds)
        elif set(item) in ({"event"}, {"event", "data"}) and isinstance(item["event"], str) and item["event"]:
            ctx.trace_step(Event(name=item["event"], data=item.get("data")))
        else:
            raise ValueError("Invalid event envelope")
        settle()
        if "event" in item:
            advance()
    return emitted, records, history


def _covered(records):
    return {row["site"] for row in records if row["witness"]}


def _search(doc, policy, inventory, depth, limit, deadline):
    # Each frontier entry is one sequence. A single budget includes initialization,
    # every extension and the full first-level kind survey, even after gate coverage.
    rejected = []
    required = set(inventory.sites)
    remaining = set(required)
    candidates = []
    matrix = defaultdict(set)
    count = 0
    truncated = False
    # Each level is lazy, so a wide input matrix never allocates the whole
    # product. Complete the first-level survey even if initialization suffices.
    for level in range(depth + 1):
        complete = False
        for index, tape in enumerate(product(inventory.events, repeat=level)):
            # Finish the sibling survey for the prefix that completed coverage.
            if complete and index % len(inventory.events) == 0:
                break
            if count >= limit or time.monotonic() >= deadline:
                truncated = True
                break
            count += 1
            try:
                emitted, records, history = _run(doc, policy, inventory.sites, tape, inject=True)
            except _Unsettled as error:
                rejected.append(dict(tape=tape, reason=str(error)))
                continue
            coverage = _covered(records)
            for item in records:
                matrix[item["site"]].add((item["result"], item["boolean"], *item["operands"]))
            if coverage or not tape:
                candidates.append((coverage, emitted, records, history))
            remaining -= coverage
            complete = level > 0 and not remaining
        if truncated or (level and not remaining) or not inventory.events:
            break

    # Keep whole observed sequences. A tie favors fewer steps and then discovery order.
    selected = []
    missing = required.copy()
    while missing and candidates:
        winner = max(candidates, key=lambda row: (len(row[0] & missing), -len(row[1])))
        if not winner[0] & missing:
            break
        selected.append(winner)
        missing -= winner[0]
    if not selected and candidates:
        selected.append(candidates[0])
    return selected, {k: sorted(v) for k, v in matrix.items()}, count, truncated, rejected


def _result(sites, missing, unreadable, limited):
    if limited:
        return "limited"
    if unreadable:
        return "unreadable"
    if missing:
        return "shortfall"
    return "covered" if sites else "no-payload-sites"


def _identity(doc, policy):
    return dict(format=_FORMAT, chart=chart_digest(doc), policy="payload-v1",
                numeric_fields=sorted(policy.numeric_fields), execution="strict",
                ordering="tolerant", clock="logical", reset="before-each-tape")


def generate_payload_vectors(chart: Path, *, out_dir: Path, numeric_fields=(),
                             max_depth: int = 4, max_candidates: int = 2000,
                             time_budget_ms: int = 30000) -> Path:
    """Write a separate manifest of replayable sequences for one payload chart.

    The caller supplies numeric declaration paths from the admitting compiler.
    A limited or incomplete result carries evidence but never earns admission.
    """
    started = time.monotonic()
    if any(type(n) is not int or n < 0 for n in (max_depth, max_candidates, time_budget_ms)):
        raise ValueError("Expected nonnegative integer limits")
    doc, policy = _load(chart, numeric_fields)
    inventory = discover(doc)
    depth = min(max_depth, 2) if inventory.reduced else max_depth
    survey = _search(
        doc, policy, inventory, depth, max_candidates, started + time_budget_ms / 1000)
    chosen, matrix, count, limited, rejected = survey
    output = Path(out_dir)
    output.mkdir(parents=True, exist_ok=True)
    manifest = output / "payload-manifest.json"
    if manifest.exists():
        raise FileExistsError(manifest)
    tapes = []
    missing = set(inventory.sites)
    for i, (coverage, steps, records, history) in enumerate(chosen):
        missing -= coverage
        content = "".join(encode(item) + "\n" for item in steps).encode()
        path = output / f"payload-{i}.jsonl"
        with path.open("xb") as stream:
            stream.write(content)
        tapes.append(dict(file=path.name, sha256=_digest(content), observations=records,
                          history=history))
    data = dict(**_identity(doc, policy), sites=inventory.sites, tapes=tapes,
                unreadable=inventory.unreadable, missing=sorted(missing),
                matrix=matrix, rejected=rejected, proposals=inventory.events, truncated=limited,
                candidates=count, max_candidates=max_candidates, time_budget_ms=time_budget_ms,
                max_depth=max_depth, effective_depth=depth, reduced=inventory.reduced,
                status=_result(inventory.sites, missing, inventory.unreadable, limited))
    with manifest.open("xb") as stream:
        stream.write(encode(data).encode())
    _replay(chart, manifest, policy.numeric_fields, survey)
    return manifest


def replay_payload_vectors(chart: Path, manifest: Path, *, numeric_fields=()) -> dict:
    """Reload the exported bytes and re-establish observations and coverage from scratch."""
    return _replay(chart, manifest, numeric_fields, None)


def _replay(chart, manifest, numeric_fields, survey):
    doc, policy = _load(chart, numeric_fields)
    inv = discover(doc)
    raw = Path(manifest).read_bytes()
    data = json.loads(raw)
    if not isinstance(data, dict) or encode(data).encode() != raw:
        raise ValueError("Noncanonical payload manifest")
    identity = dict(**_identity(doc, policy), sites=inv.sites, unreadable=inv.unreadable,
                    proposals=inv.events, reduced=inv.reduced)
    for field, expected in identity.items():
        if field not in data or encode(data[field]) != encode(expected):
            raise ValueError(f"Payload manifest mismatch: {field}")
    if type(data.get("truncated")) is not bool or not isinstance(data.get("tapes"), list):
        raise ValueError("Missing payload metadata")
    for field in ("candidates", "max_candidates", "max_depth", "effective_depth", "time_budget_ms"):
        if type(data.get(field)) is not int or data[field] < 0:
            raise ValueError(f"Invalid payload metadata: {field}")
    count = data["candidates"]
    depth = min(data["max_depth"], 2) if inv.reduced else data["max_depth"]
    if (count > data["max_candidates"] or depth != data["effective_depth"]
            or (not data["time_budget_ms"] and count)):
        raise ValueError("Inconsistent payload limits")
    if survey is None:
        # Verify exactly the recorded BFS prefix, even for a wall-clock cutoff.
        # A slower machine must fail closed if it cannot reproduce the prefix.
        deadline = time.monotonic() + data["time_budget_ms"] / 1000
        survey = _search(doc, policy, inv, depth, count, deadline)
    selected, matrix, actual, limited, rejected = survey
    if (actual != count or limited != data["truncated"] or encode(matrix) != encode(data.get("matrix"))
            or encode(rejected) != encode(data.get("rejected"))):
        raise ValueError("Payload survey mismatch")
    if len(selected) != len(data["tapes"]):
        raise ValueError("Incomplete payload coverage set")
    missing = set(inv.sites)
    for i, tape in enumerate(data["tapes"]):
        if not isinstance(tape, dict) or tape.get("file") != f"payload-{i}.jsonl":
            raise ValueError("Invalid tape path or order")
        raw = (Path(manifest).parent / tape["file"]).read_bytes()
        if _digest(raw) != tape.get("sha256"):
            raise ValueError("Payload tape digest mismatch")
        expected = selected[i][1]
        if raw != "".join(encode(step) + "\n" for step in expected).encode():
            raise ValueError("Payload inputs or time advances changed")
        steps = [json.loads(line) for line in raw.splitlines()]
        _, observations, history = _run(doc, policy, inv.sites, steps)
        if encode(observations) != encode(tape.get("observations")) or encode(history) != encode(tape.get("history")):
            raise ValueError("Payload witness or observation mismatch")
        if encode(_run(doc, policy, inv.sites, steps, observe=False)[2]) != encode(history):
            raise ValueError("Unobserved replay diverged")
        missing -= _covered(observations)
    status = _result(inv.sites, missing, inv.unreadable, data["truncated"])
    if sorted(missing) != data.get("missing") or data.get("status") != status:
        raise ValueError("Payload coverage mismatch")
    return dict(status=status, rejected=len(rejected), candidates=count, tapes=len(selected),
                unreadable=inv.unreadable, missing=sorted(missing))
