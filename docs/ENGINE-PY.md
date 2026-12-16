<p align="center"><img src="../scjson.png" alt="scjson logo" width="200"/></p>

# Python Engine — User Guide

This guide explains how to use the Python execution engine and the companion tools to trace charts, compare against a reference engine, generate test vectors, and sweep corpora. It is a user‑facing companion to the development checklist in `docs/TODO-ENGINE-PY.md`.

Looking for deeper implementation details? See the architecture reference at `py/ENGINE-PY-DETAILS.md`.

For cross-language parity and [SCION](https://www.npmjs.com/package/scion) comparison details, see `docs/COMPATIBILITY.md`.

## Navigation

- This page: User Guide
  - [Overview](#overview)
  - [Quick Start](#quick-start)
  - [Event Streams](#event-streams-eventsjsonl)
- [Vector Generation](#vector-generation)
  - [Time Control](#time-control)
- Architecture & in-depth reference: `py/ENGINE-PY-DETAILS.md`
- Compatibility Matrix: `docs/COMPATIBILITY.md`

## Overview

In the Python and ECMAScript datamodels, an inline character-data initializer
such as `<data id="items">[1,2,3]</data>` supplies an array. The engine decodes
JSON literals at initialization and keeps other character data as authored
text. The XML and SCJSON loaders use the same rule. The converter preserves
the original character data for round trips. The executable IR records the
decoded constant in the data slot and reserves `expr_source` for an authored
`expr` attribute.

For strict, safe Python execution with automatic early root entry, a
syntactically invalid root `<data expr="...">` leaves its field empty.
The engine queues one `error.execution` for each invalid declaration in
source order before entry actions can enqueue their own events.

For `<send>` and `<donedata>`, literal `<content>` text keeps its characters,
including surrounding whitespace. Thus `<content>42</content>` delivers the
string `"42"`, while `<content expr="6 * 7"/>` delivers the number `42`.
Mixed content keeps text and qualified XML elements in order. An inline
`<invoke><content><scxml>…</scxml></content></invoke>` carries a nested chart.

The Python engine executes SCXML/SCJSON statecharts and can emit deterministic JSONL traces of execution. A set of CLI utilities help you:

- Run the Python engine and collect traces
- Compare Python traces against a reference engine ([SCION](https://www.npmjs.com/package/scion)/Node)
- Generate input event vectors to improve coverage
- Sweep folders of charts, auto‑generate vectors, and aggregate coverage

Key components (paths relative to repo root):

- `py/scjson/cli.py` – main CLI, including `engine-trace`
- `py/exec_compare.py` – compare Python vs reference (and optional secondary)
- `py/exec_sweep.py` – sweep a directory and compare all charts
- `py/vector_gen.py` – event vector generator with coverage heuristics

Traces are line‑delimited JSON objects with fields: `event`, `firedTransitions`, `enteredStates`, `exitedStates`, `configuration`, `actionLog`, `datamodelDelta`.

## Quick Start

1) Engine trace (Python only)

```bash
python -m scjson.cli engine-trace -I tests/exec/toggle.scxml \
  -e tests/exec/toggle.events.jsonl -o toggle.python.trace.jsonl --xml \
  --leaf-only --omit-delta
```

Notes:
- `-I` points at the input chart; add `--xml` for SCXML input, omit for SCJSON.
- `-e` supplies a JSONL events file (see “Event Streams”).
- Normalization flags reduce noise and keep traces deterministic.

2) Compare against reference engine

```bash
python py/exec_compare.py tests/exec/toggle.scxml \
  --events tests/exec/toggle.events.jsonl \
  --reference "node tools/scion-runner/scion-trace.cjs" \
  --leaf-only --omit-delta
```

If you omit `--events`, you can ask the tool to generate vectors:

```bash
python py/exec_compare.py tests/exec/toggle.scxml \
  --generate-vectors --gen-depth 2 --gen-variants-per-event 3
```

3) Sweep a directory of charts

```bash
python py/exec_sweep.py tutorial \
  --glob "**/*.scxml" \
  --reference "node tools/scion-runner/scion-trace.cjs" \
  --generate-vectors --gen-depth 2 --gen-variants-per-event 3 \
  --workdir uber_out/sweep
```

When `--workdir` is provided and vectors are generated, a `coverage-summary.json` is written with aggregated coverage across charts.

---

Back to
- Architecture & reference: `py/ENGINE-PY-DETAILS.md`
- Compatibility Matrix: `docs/COMPATIBILITY.md`

## Event Streams (.events.jsonl)

Event streams are newline‑delimited JSON objects, one per event:

```json
{"event": "start"}
{"event": "go", "data": {"flag": true}}
```

Accepted keys:
- `event` (or `name`) – string event name
- `data` – optional payload (object, number, string, etc.)

Control tokens:
- `advance_time` – number of seconds to advance the Python engine's mock clock
  before the next external event is processed. This is ignored by reference
  engines that only consume `event`/`name`, but lets the Python engine flush
  delayed `<send>` timers between stimuli to better match engines that do not
  model time explicitly.

## Time Control

By default, an `{"advance_time": N}` control token advances the Python engine's
mock clock without emitting a trace step. This keeps event scripts comparable
with reference tools that only report externally visible event steps. Pass
`--emit-time-steps` when due timers must be visible even if no subsequent
external event occurs.

Example:

```bash
python -m scjson.cli engine-trace -I chart.scxml --xml \
  -e stream.events.jsonl --leaf-only --omit-delta
```

Notes:
- With `--emit-time-steps`, the synthetic step sets `event` to `null` and
  otherwise follows the same normalization rules (`--leaf-only`, `--omit-*`).
- Leave `--emit-time-steps` unset when comparing against tools that do not emit
  synthetic time steps.

## Vector Generation

`py/vector_gen.py` generates compact event sequences to explore a chart’s behavior. It extracts an event alphabet and uses coverage‑guided search with payload heuristics.

Core features:
- Alphabet extraction from transition `event` tokens (skips wildcards/prefix patterns)
- Payload heuristics from `cond` expressions on `_event.data.*`:
  - Truthiness / negation (True/False)
  - Equality/inequality and numeric thresholds
  - Membership tests (including reversed forms and datamodel containers)
  - Chained/split numeric ranges
- Payload fusion:
  - Merge non‑conflicting per‑condition hints for richer payloads
  - One‑hot “branch flipping” variants (positive for one condition, negatives for others)
- Auto‑advance detection: if the chart schedules delayed sends during init, the generator recommends and applies a small initial time advance

CLI usage:

```bash
python py/vector_gen.py path/to/chart.scxml --xml \
  --out ./vectors --max-depth 2 --limit 1 \
  --variants-per-event 3 --advance-time 0 \
  # use --no-auto-advance to disable delayed-send detection
```

Outputs written alongside the chart’s base name:
- `<name>.events.jsonl` – generated event sequence
- `<name>.coverage.json` – coverage summary for the sequence
- `<name>.vector.json` – metadata including `advanceTime`, `sequenceLength`, and hint counts

`exec_compare` and `exec_sweep` adopt the recommended `advanceTime` from `.vector.json` when you use `--generate-vectors` and do not pass an explicit `--advance-time`.

The number of candidate payload variants per event is capped by `--variants-per-event`.

Mid-sequence time advance injection
- When the chart schedules delayed `<send>` events after initialization, the
  generator now injects control tokens (`{"advance_time": N}`) between external
  stimuli in `<name>.events.jsonl` so those timers are released before the next
  event. The `engine-trace` CLI understands these tokens and advances the
  interpreter’s mock clock without emitting a trace step; the [SCION](https://www.npmjs.com/package/scion) reference
  runner ignores them (it only looks at `event`/`name`).

This behavior improves cross-engine parity when the reference does not model
time, while keeping the event stream format backward compatible.

## Parallel state completion

When a region enters a final child, the engine queues
`done.state.<regionId>`. It also checks the active configuration of every
region of the enclosing parallel. When the last outstanding region reaches
final, its own completion is queued first, followed by
`done.state.<parallelId>`. Consuming that parent event can select an ordinary
transition on the parallel.

Alex Z 417 makes the distinction observable. Its two eventless transitions
can enter both region finals before the first completion event is consumed.
A trace at dequeue time can therefore show both finals even for the first
region event. To verify the timing, record the active finals **at enqueue**,
or hold one region open while its sibling finishes. Drain immediate work
before advancing the one-second timeout in the original chart.
[Parallel completion checklist](TODO-ENGINE-PY.md) · [Python completion predicate](../py/scjson/context.py#L1790)

## Invoke & Finalize Semantics

The engine supports a practical subset of `<invoke>` to unblock testing and
preserves key [SCION](https://www.npmjs.com/package/scion)-compatible behaviors:

- Start timing: Invocations declared on states are started at the end of the
  macrostep in which the state is entered and remains active (entered-not-exited).
- Parent↔Child event flow: Children can raise events to the parent with
  `<send target="#_parent">`; parents can target active children via
  `#_child`/`#_invokedChild`, `#_<invokeId>`, or the child session URI
  exposed as `_event.origin`. Delayed sends to a child session URI use the
  sender's clock and remain cancelable by send ID. When
  `autoforward="true"`, external parent events are forwarded to active
  invocations.
- Finalization: A real child output or id-specific completion runs its
  owning `<finalize>` before transition selection, with the actual event
  visible in that owner's scope. Earlier child outputs precede completion.
  The generic `done.invoke` compatibility alias has no finalizer. Live
  child cancellation discards pending child notifications and runs no
  finalizer. Mock and unavailable-child handlers retain the historical
  finalize hooks.
- Child machines: Nested SCXML/SCJSON invocations bubble their events back to
  the parent. Completion is detected via `done.state.<childRootId>`; the handler
  then emits `done.invoke` events to the parent queue.

For implementation notes and lower-level details, see `py/scjson/ENGINE.md`.

## Normalization and Flags

These flags appear on `engine-trace`, `exec_compare`, and `exec_sweep` to keep output reproducible and focus comparisons:

- `--leaf-only` – restricts `configuration`, `enteredStates`, and `exitedStates` to leaf states
- `--omit-delta` – clears `datamodelDelta` (step 0 is still normalized)
- `--omit-actions` – clears `actionLog`
- `--omit-transitions` – clears `firedTransitions`
- `--advance-time <seconds>` – advances mock time before event processing (and propagates to child invocations)

Step‑0 normalization: both Python and reference traces get `datamodelDelta` and `firedTransitions` cleared at step 0. Leaf‑only state filtering further reduces step‑0 variance.

## Running through deadlines

For settled outcomes, `engine-verify --advance-time N` uses
`DocumentContext.run_for(N, steps=...)`. It processes ready work first, visits
each deadline through the endpoint and settles the parent before advancing
again. It recalculates the next deadline across live SCXML sessions after each
reaction. Exiting an invoking state at one second can therefore cancel a
two-second child before completion (W3C 237). New sessions receive only the
remaining time. At ties, release the parent's timers in existing queue order
before visiting children in invocation order. Opaque handlers receive elapsed
intervals but expose no deadlines. The root microstep budget applies across
the whole call. The same limit separately bounds deadline visits, including
child-only work. Exhaustion stops the run at the current instant.

`advance_time` remains a queue operation. It advances the full interval and
pumps children without dispatching root events. Callers driving individual
trace steps must visit each deadline and drain the queue before advancing
again. A single bulk release followed by `run()` can miss cancellation.
The trace CLI retains its step-zero and control-token behavior.

Explicit time uses exact rational seconds. `logical_clock_seconds` exposes
the session clock as a Python `Fraction`. Elapsed float arguments use their
decimal spelling. Durations in XML use the authored digits and unit before
conversion. No tolerance moves a deadline earlier. Live clocks still sample
monotonic time at dispatch, with one scheduling instant for sends in the
same step. Switching to explicit time freezes the last sampled instant.
Children of a logical session inherit its clock before initial entry.

Registration policy (Specification Required) applies to this Python runner.
No trace fields or SCXML syntax change.

## Reference Engine ([SCION](https://www.npmjs.com/package/scion))

The default reference is the [SCION](https://www.npmjs.com/package/scion) Node implementation; a helper script is included. `exec_compare` and `exec_sweep` automatically use it when present.

Setup once:

```bash
cd tools/scion-runner
npm install
```

Point `exec_compare`/`exec_sweep` at it explicitly with:

```bash
--reference "node tools/scion-runner/scion-trace.cjs"
```

Alternatively set `SCJSON_REF_ENGINE_CMD` in your environment. When other engines are added, they should default to comparing back to [SCION](https://www.npmjs.com/package/scion) as the reference.

## Examples

Trace and compare with generated vectors:

```bash
python py/exec_compare.py tests/exec/toggle.scxml \
  --generate-vectors --gen-depth 2 --gen-variants-per-event 2 \
  --reference "node tools/scion-runner/scion-trace.cjs"
```

Sweep a folder and write coverage summary:

```bash
python py/exec_sweep.py tutorial \
  --glob "**/*.scxml" --generate-vectors \
  --gen-depth 2 --gen-variants-per-event 3 \
  --workdir uber_out/sweep \
  --reference "node tools/scion-runner/scion-trace.cjs"
```

Generate vectors only (no compare):

```bash
python py/vector_gen.py examples/demo.scxml --xml \
  --out ./vectors --max-depth 2 --variants-per-event 3
```

## Coverage

Coverage is a simple aggregate of unique:
- Entered state IDs
- Fired transitions (by source and targets)
- `done.*` events
- `error*` events

`exec_sweep` aggregates coverage for generated vectors and writes a `coverage-summary.json` when `--workdir` is provided. Per‑chart coverage sidecars are written by `vector_gen.py`.

## Troubleshooting

The timer-oracle candidate prioritizes internal raises over ready external
sends, and cancel removes all matching undelivered sends. A bare transition
event matches dot-delimited descendants. An invalid early-bound root Python
initializer queues an execution error before chart entry. The register records
the original failures and the exact qualification wheel.
[Oracle corrections in ERRATA-020–022](concepts/ERRATA.md#errata-020--internal-event-priority-and-cancellation-of-pending-sends)

SCION 5.0.4 and Python agreed on the bare and trailing-wildcard spellings
in the descriptor probe. For the trailing-period spelling, Python follows
the W3C equivalence rule. SCION 5.0.4 stayed in the waiting state on that
probe. Handler-generated execution errors also retain their explicit queue
placement and legacy alias. The authored-raise FIFO checks cover ordinary
raises and local sends. [W3C event descriptors](https://www.w3.org/TR/scxml/#EventDescriptors)

The [nested descriptor regression](../py/tests/test_event_descriptors.py)
covers a guarded child and its parent's `wire timeout` transition through
both loaders. The child accepts `wire.break` first. An out-of-order
`wire.ack` or a rejected `wire.break.extra` reaches the parent. Neither
`wireless.ack` nor `Wire.ack` matches. This exercises the existing
[ERRATA-022 correction](concepts/ERRATA.md#errata-022--bare-event-descriptor-fails-to-select-its-descendants).

- If `engine-trace` is unavailable, `exec_compare` falls back to an inline Python runner.
- For SCXML inputs that schedule delayed sends during init, use `--advance-time` (or rely on generator auto‑detection) so those timers are flushed before the first external event.
- If Node is unavailable, you can still run `exec_sweep` by using the Python engine as the reference: `--reference "$(python -c 'import sys;print(sys.executable)') -m scjson.cli engine-trace"`.

## More Details

For design notes, implementation status, and known limitations, see: `py/scjson/ENGINE.md` and `docs/TODO-ENGINE-PY.md`.
