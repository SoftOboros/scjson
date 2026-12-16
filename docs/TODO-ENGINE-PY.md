<p align="center"><img src="../scjson.png" alt="scjson logo" width="200"/></p>

Agent Name: python-engine-todo

Part of the scjson project.
Developed by Softoboros Technology Inc.
Licensed under the BSD 1-Clause License.

# Python Execution Engine — Checklist Plan

This checklist tracks work to take the current Python runtime (DocumentContext + Activation/Event modules) to a feature‑complete SCXML execution engine validated against a canonical reference engine.

## Scope & Goals
- [ ] Implement SCXML execution algorithm (macrostep/microstep), event processing, transition selection, conflict resolution, configuration management.
- [ ] Support compound, parallel, final, and history states (shallow/deep) with correct completion semantics.
- [ ] Implement executable content: assign, log, raise, if/elseif/else, foreach, script, send/cancel, invoke/finalize, param/content.
- [x] Provide a CLI to run a chart against an event script and emit a deterministic JSON trace for comparison. (`scjson engine-trace`)
- [ ] Validate behavior across a stock corpus by comparing traces against a canonical engine.
  - [x] Add exec_compare options (leaf-only toggle, omit fields, step-0 controls, python advance-time) and a sweep tool (`py/exec_sweep.py`).

## Reference Semantics
- [x] Decide canonical reference engine.
  - [x] Use scion-core (Node.js) as the canonical reference for behavior.
  - [x] Document rationale and guidance for scion compatibility in repo docs. (`py/scjson/ENGINE.md`)
- [ ] Provide comparison against Apache Commons SCXML 0.x as historical reference when needed (optional, for historical parity).

Decision notes (invoke/finalize ordering)
- Finalize ordering across multiple invocations completing in the same step is treated as implementation-defined in our engine by default. We defer to [SCION](https://www.npmjs.com/package/scion)’s behavior where observable and stable, but tests are tolerant (presence of both finalize-emitted events) to avoid over-constraining ordering across parallel regions. Once [SCION](https://www.npmjs.com/package/scion)’s behavior is confirmed stable for these charts, we can lock a deterministic order (e.g., document/creation order) and tighten tests accordingly.

## Roadmap (Iterations)

1) Core Algorithm & Trace
- [x] Make `scjson.context` the single runtime source (retire/repurpose `engine.py`).
- [x] Implement macrostep loop (process eventless transitions until quiescence).
- [x] Deterministic transition selection (document order, ancestor checks, conflict resolution).
- [x] Define standardized JSON trace schema (event, firedTransitions, enteredStates, exitedStates, configuration, actionLog, datamodelDelta).
- [x] Add CLI: `scjson engine-trace -I path.[scxml|scjson] [--xml] -e events.jsonl`.

2) Compound, Parallel, Final, History
- [x] Compute exit/entry sets via LCA; correct ancestor/descendant handling.
- [x] Parallel completion: parent final when all regions complete; propagate finalization.
  - Verified on docker-vm with the two original Alex Z 417 dialects from XML
    and saved SCJSON in strict Python and compiled iState executable-IR Rust.
    The queue contained one completion for each region, then exactly one for
    `s1p1` while both region finals were active. Holding either region open
    suppressed the parent event. Releasing it selected `pass`, and withholding
    it until the one-second timeout selected `fail`. Bypassing the all-regions
    check in diagnostic runtimes exposed a premature notification even on
    the unedited chart, where the final outcome still read `pass`.
    The November 22, 2026 review ZIP has SHA-256
    `7e44b6785d837cc8df2411b62812db9738f0e84fda8532d1982217bbd3c79fa1`.
    [Interpreting completion traces](ENGINE-PY.md#parallel-state-completion)
- [x] History: shallow with default transition fallback.
- [x] History: deep (restore deep descendants).
- [x] Parallel: initial entry enters all child regions.
- [x] Compare literal state membership across regions, ancestors, lifecycle
  handlers and invoked sessions against generated Rust. Verify the 15 original
  Alex Z charts with membership guards through XML and SCJSON (ERRATA-003).
- [x] Preserve the authored order of sibling `state` and `parallel` regions.
  Verify the preceding-region entry guard and the legacy state-first read
  rule in Python and generated Rust. [ERRATA-011](concepts/ERRATA.md#errata-011--structural-order-of-mixed-parallel-regions)
- [x] Use authored child order for implicit startup at the root and inside a
  compound state. Verify explicit initial actions, completion, and legacy
  SCJSON reads in Python and generated Rust. [ERRATA-012](concepts/ERRATA.md#errata-012--implicit-initial-state-selection-across-child-kinds)

3) Executable Content Phase 1
- [x] Implement assign, log, raise within onentry/onexit/transition bodies.
- [x] Implement if/elseif/else.
- [x] Implement foreach.
- [x] Initialize collections from inline JSON character data through both file
  entry points and carry the same constants into executable IR data slots.
- [x] Stop the enclosing executable block and any remaining foreach iterations
  on a failed assignment or send. Keep earlier effects and execute independent
  handlers. Cover original tests 156 and 159 through both file loaders.
- [x] Verify first-use bindings, error interruption, and XML/SCJSON
  executable order on the original charts in both dialects (ERRATA-005 through -007).
- [x] Represent literal, nested XML and inline chart payloads in both
  generated Python model families and the canonical schema. Check round trips,
  event delivery and the original 17 literal-payload roots (ERRATA-008).
- [x] Resolve every remaining authored-outcome discrepancy in the original
  ECMA pilot (ERRATA-009). The [errata register](concepts/ERRATA.md) owns
  the per-case closure checks.
- [x] Recover the 17 reproducible Windows qualification failures and check
  native command arguments, long paths, and local includes on Linux and
  Windows (ERRATA-010).
- [x] Replace `eval` with safe expression evaluator/sandbox; document trust model and add `--unsafe-eval` for trusted runs.

4) Events, Timers, and External I/O
- [x] Basic internal `EventQueue` for external/internal events.
- [x] `<send>` (delay, target), `<cancel>` by ID; external sinks.
- [x] Emit error events (`error.execution`, `error.communication`, …) into trace.
- [x] Keep decimal sends and explicit time exact across clock epochs and
  live children. Test the last tick and a strictly early observation.
- [x] Visit live SCXML deadlines in order in `run_for` and `engine-verify`.
  Cover W3C 237 cancellation, ties and a shared step budget. Preserve
  release-only `advance_time` for trace and queue consumers.
- [x] Timers with mock clock for deterministic tests. (Delayed `<send>` scheduling uses `DocumentContext.advance_time` for deterministic control.)

5) Invoke / Finalize
 - [x] Add scaffolding: InvokeRegistry + mock handler; start/cancel on state entry/exit; `<finalize>` executes on completion/cancel; emits `done.invoke` and `done.invoke.<id>`.
 - [x] Implement basic `<invoke>` lifecycle with `autoforward` and child bubbling.
 - [x] Support child `<send target="#_parent">` and parent `<send target="#_child">`.
 - [x] Handle inline `<invoke><content>` SCXML and file: URIs, type URI normalization.
 - [x] Complete `<param>`/`<content>` mapping and `_event` exposure for finalize (tests added).
 - [x] Expand registry: `mock:immediate`, `mock:record`, `mock:deferred`, `scxml`/`scjson` child; tests for ordering and concurrency.

6) Robustness & Performance
- [x] Lax vs strict execution modes; unknown element/attribute behavior.
- [x] Snapshot sizing/log filters; reproducible ordering for sets. (engine-trace: --leaf-only, --omit-actions, --omit-delta, --omit-transitions; deterministic ordering for datamodelDelta)
 - [x] Update `ENGINE.md` to match implementation and trace schema.

## Status Snapshot — 2025-09-30
- Engine executes `if`/`elseif`/`else`, `foreach`, `<send>` (immediate + delayed), `<cancel>`, and transition bodies in authoring order.
- Parallel completion: emits `done.state.<regionId>` events per region and `done.state.<parallelId>` when all regions are final. Compound states emit `done.state.<parentId>` with `<donedata>` payload.
- History: shallow and deep restore supported. Default history transition actions execute when no snapshot exists.
- Delayed `<send>` tasks schedule against `DocumentContext` and are advanced deterministically with `advance_time`; external targets enqueue `error.communication` and are skipped.
- Transition, if, and elseif conditions use the selected datamodel's truth
  test. A failed evaluation enqueues `error.execution` and yields false.
  A foreach array or assignment error enqueues this event and stops its enclosing
  executable block. An undeliverable external send stops its block with
  `error.communication`. Execution errors go to the front of the queue and
  communication errors go to the back.
- Tutorial sweep (`py/uber_test.py::test_python_engine_executes_python_charts`) honors `ENGINE_KNOWN_UNSUPPORTED` and is being reduced as features land.
- Textual `<send><content>` blocks are normalized during JSON ingestion; location attributes receive autogenerated IDs before Pydantic validation.
- Integration tests cover textual, expression, and nested markup payloads emitted by `<send>`.
- Documentation in `py/scjson/ENGINE.md` describes done events, history semantics, transition-body ordering, and error events.
- Invoke coverage (W3C): with timer advance (`--advance-time 3`), tests 253, 338, 422, 554 pass via `engine-verify`.

## Test Strategy

Reference Engine Runner
- [ ] Implement Java runner wrapper (preferred):
  - [ ] Load SCXML with Commons SCXML2, consume JSONL events on stdin, emit standardized trace on stdout.
  - [ ] Package as Maven exec target or fat‑jar under `java/runner`.
- [x] Implement Node runner wrapper (fallback, if Java runner not feasible): thin `scion-core` script emitting the same trace format (see `tools/scion-runner/scion-trace.cjs`).

Artifacts & Datasets
- [ ] Use tutorial submodule + permissible W3C tests as stock corpus.
- [x] Add `tests/exec/` with curated charts and JSONL event scripts.
- [x] `py/uber_test.py` sweeps tutorial Python charts with skip-aware `ENGINE_KNOWN_UNSUPPORTED` handling and aggregated failure output.

Trace Schema (per line JSON)
- [x] `step`: integer.
- [x] `event`: `{ name, data } | null`.
- [x] `firedTransitions`: `[{ source, targets:[...], event, cond }]`.
- [x] `enteredStates`: `[stateId]`.
- [x] `exitedStates`: `[stateId]`.
- [x] `configuration`: `[stateId]` (sorted).
- [x] `actionLog`: `[string]` (optional; stable order).
- [x] `datamodelDelta`: `{ key: newValue }` (optional; only changed keys).

Harness Logic
- [x] Python runner produces `py.trace.jsonl`.
- [x] Reference runner produces `ref.trace.jsonl`.
- [x] Normalizer for ordering and simple type normalization.
- [x] Step-by-step diff and summary (first differing step, mismatch counts).
- [x] Report totals similar to `uber_test` (files and item mismatches).

CLI Additions (Python)
- [x] Implement `scjson engine-trace`.
- [x] Inputs: `--xml`, `-I/--input`, `-e/--events`, `-o/--out`.
 - [x] Options:
  - [x] `--lax/--strict`
  - [x] `--unsafe-eval` (default off)
  - [x] `--max-steps`

Comparison Tooling
- [x] Add `py/exec_compare.py` to drive both runners and diff traces with CI‑friendly exit codes.
- [x] Support optional secondary comparisons via CLI/env overrides.

## Milestones & Deliverables
- [x] M1: Core trace + macrostep + CLI; trace unit tests; 10 simple charts pass vs chosen runner.
- [x] M2: Parallel + finalization + shallow history; expanded corpus; runner usage docs.
- [x] M3: Safe expression evaluator; exec content conformance; increased coverage.
- [x] M4: send/cancel/timers with mock clock; error events; trace schema stabilized.
- [ ] M5: invoke/finalize with mocks; CI job for full corpus diff. Invoke/finalize mocks and child-machine coverage have landed; the full-corpus CI diff remains open.

## Risks & Mitigations
- [x] Decide on reference engine if Maven hoops block Java; switch to a free alternative with comparable authority. SCION/scion-core is the canonical behavioral reference.
- [x] Constrain expression features to cross‑engine subset or inject via event data; provide Python‑only mode for advanced expressions. (safe sandbox by default; presets via --expr-preset with optional --expr-allow/--expr-deny; Python eval with --unsafe-eval)
- [ ] Enforce deterministic ordering where SCXML permits implementation choice.

## Acceptance Criteria
- [ ] Python traces match reference traces for the selected corpus (configuration, fired transitions, entry/exit actions).
- [ ] CI job executes the harness and reports zero mismatches.
- [ ] Documentation (`ENGINE.md`, this TODO, CLI help) is updated.

## Immediate Next Steps
 - [x] Update `py/scjson/ENGINE.md` with current limitations (skip list, `<script>` noop, external send targets) and safe-eval guidance.
- [x] Add focused unit tests covering delayed `<send>` scheduling/cancellation via `DocumentContext.advance_time`.
- [x] Add integration coverage for normalized `<send><content>` payloads to ensure parity with scion-core. (`py/tests/test_engine.py::test_send_content_*`)
- [x] Add focused tests for deep history across parallel and donedata precedence (content dominates params).
- [x] Add ordering tests for `error.execution` and `error.communication` vs normal events; prioritize error events in the queue.
- [x] In early-bound root Python execution, strict or lax, queue one internal
  `error.execution` per invalid root initializer before automatic entry
  actions and leave its location empty. Late binding keeps its existing
  behavior. Amended at merge step 1 (owner answer O2), which widened 0.4.4's
  strict-only scope; see
  [ERRATA-021](concepts/ERRATA.md#errata-021--invalid-early-root-data-initializer-loses-the-execution-error).
- [x] Finalize evaluation in parallel (234): Added unit ensuring only the completing invocation's `<finalize>` runs and canceled siblings do not. (`py/tests/test_engine.py::test_finalize_only_runs_in_invoking_state_in_parallel`)
- [x] SCXML Event I/O metadata: `_event.origintype` and `_event.invokeid` populated for child↔parent sends; explicit `#_<invokeId>` parent→child target supported.
- [x] Untargeted SCXML `<send>`: the external event carries `_event.origin = "#_scxml_<sessionid>"` and the SCXML processor `origintype`, as a self-addressed send does; internal, platform and host events stay without origin. Original 336 and 349 in both dialects and ECMAScript 352 pass. See [ERRATA-028](concepts/ERRATA.md#errata-028--untargeted-scxml-sends-carry-no-origin). (`py/tests/test_untargeted_origin.py`)
- [x] Invoke start semantics: execute `<invoke>` at macrostep end for states entered and not exited; implement multi-event matching for transitions (`event="a b"`).
- [x] W3C sweep (253/338/422/554): `engine-verify` outcomes are pass when using `--advance-time`; `exec_compare` leaf-only normalization matches on 554; others differ at step 0 due to initial transition visibility. Step-0 normalization now strips `datamodelDelta` and `firedTransitions`, with optional stripping of `enteredStates`/`exitedStates` gated by `--keep-step0-states`.
- [x] Emit a generic `error` alias alongside `error.execution` to improve compatibility with charts listening for `error.*`.
- [x] Add spec-conformant invalid-assign handling: assigning to a non-existent location now enqueues `error.execution` and does not create a new variable; this enables W3C `test401.scxml`. Removed from `ENGINE_KNOWN_UNSUPPORTED`.
- [x] Review `ENGINE_KNOWN_UNSUPPORTED` in `py/uber_test.py` and plan removals as features land. With initialized tutorial data, W3C optional `test457.scxml` now reaches `pass` and was removed; remaining entries are retained with inline reasons for unsupported BasicHTTPEventProcessor and event payload normalization behavior.
- [x] Correct `docs/ENGINE-PY.md` time-control wording: `advance_time` control tokens do not emit trace steps by default; synthetic time steps require `--emit-time-steps`.

New work items (updated plan)
- [ ] Invoke/finalize
  - [ ] Investigate [SCION](https://www.npmjs.com/package/scion) finalize ordering across multiple simultaneous completes; if stable, adopt the same deterministic policy (e.g., document order) and tighten ordering tests; otherwise keep tolerant presence checks.
  - [ ] Add CI knob to run [SCION](https://www.npmjs.com/package/scion)-backed comparisons on a subset of invoke/finalize charts when Node is available.
- [ ] Vector generation (Phase 3)
  - [ ] Delta-preserving minimization focused on unique firedTransitions and enteredStates.
  - [ ] Heuristics for disjunctions and nested structures; expand negative payload construction.
  - [x] Optional injection of advance_time within sequences when delayed sends are detected after init.
  - [ ] Expand sweep corpus with more parallel + history + invoke combinations and step-0 variance charts.
  - [ ] Documentation
  - [x] docs/ENGINE-PY.md: add “Invoke & Finalize semantics” section describing done.invoke id-specific vs generic, finalize-before-done behavior in same microstep, and ordering notes across parallel.

---

## Vector Generation & Coverage (New Initiative)

Goal: Automatically generate event vectors for each chart to maximize behavioral coverage and compare Python traces vs scion for those vectors. This replaces ad‑hoc fixtures with a principled, repeatable process that scales.

Planned Components
- Analyzer & Alphabet
  - Extract transition event tokens (split lists; ignore wildcard/prefix patterns), done/state and invoke hints.
- Simulator & Coverage
  - Track entered states, fired transitions, and done/error events from engine traces.
- Vector Search (bounded)
  - Coverage‑guided BFS over the event alphabet (depth ≤ 2–3), prune when no delta.
  - Include “complete” when mock:deferred invoke is present; insert advance_time when needed.
- Payload Heuristics (Phase 2)
  - Toggle simple booleans/numerics from cond/expr identifiers to flip branches.
  - Auto-detect delayed sends during init and recommend an advance_time.
- Emission & Compare
  - Emit vectors as `.events.jsonl` + `.coverage.json`, integrate with `exec_compare --generate-vectors` and `exec_sweep --generate-vectors`.
- Minimization & Reporting
  - Trim vectors; aggregate coverage across charts into a sweep summary.

Deliverables
- `py/vector_gen.py`, `py/vector_lib/*`: generator + helpers
- `py/exec_compare.py`: vector integration flags and coverage printout
- `py/exec_sweep.py`: vector generation, coverage aggregation, JSON summary in workdir

Phases & Checklists
- Phase 1 (landed): core generator, depth‑limited BFS, coverage sidecar, compare integration.
- Phase 2 (landed): payload heuristics and branch flipping, auto-advance detection, limits.
  - [x] Analyzer extracts ``_event.data`` paths and comparators from ``cond``.
  - [x] Membership (including reversed and datamodel containers); chained/split ranges.
  - [x] Search accepts data-bearing stimuli and simulates payloads.
  - [x] One‑hot payload fusion to flip branches; bounded by ``--variants-per-event``.
  - [x] Generator emits events with ``data`` payloads and writes sidecars:
        ``.coverage.json`` and ``.vector.json`` (with ``advanceTime`` hint).
  - [x] exec_compare/exec_sweep adopt ``advanceTime`` from ``.vector.json``
        when ``--advance-time`` is not explicitly provided.
  - [x] Add ``--variants-per-event`` knobs on vector_gen/compare/sweep.
- Phase 3: parallel/invoke refinements and minimization.
## Published 0.4.3 timer and initialization oracle corrections

Acceptance follows the W3C SCXML processing algorithm, event descriptors,
data initialization, and cancel semantics. The existing event names and trace
fields apply. These are behavioral corrections to the Python reference.

- An internal raise MUST be consumed before a ready external send. Authored
  raises and local sends MUST retain their relative order within their queue.
  Existing handler-error aliases and invocation notifications have dedicated
  ordering rules. Original Alex Z 423 in both dialects MUST reach
  its authored pass final. Removing the raise MUST change the result.
- An early-bound root Python data expression with invalid syntax MUST queue
  `error.execution` before chart entry. The data location MUST remain declared
  and assignable. Original Python 277 MUST reach pass after assigning that
  location, and its valid-initializer control MUST take the timeout.
- A bare event descriptor MUST match the exact token or its dot-delimited
  descendants. Cancellation MUST remove every matching undelivered send,
  including sends ready for external delivery. Repeated execution of one
  authored send is the duplicate-ID witness.
- Verify both XML and saved SCJSON, the original public-wheel failures and the
  candidate successes, with independent observations from generated software.

[W3C SCXML](https://www.w3.org/TR/scxml/) · [Errata register](concepts/ERRATA.md)

## Indented ECMAScript entry scripts

- [x] Remove common CDATA indentation before lowering or executing an
  inline ECMAScript script. Keep string literals unchanged.
- [x] Allow a numeric list assignment at the first free index. Verify
  the empty list, first write, and replacement through both file loaders.
- [x] Record the original SoS chart and generated target readback from
  Docker VM.

[ERRATA-023](concepts/ERRATA.md#errata-023--indented-entry-scripts-fail-to-write-the-first-free-array-index)

## ECMAScript statements and invoked SCXML sessions

- [x] Execute a simple initialized `var` statement for an existing visible
  ECMAScript data location. Keep the bounded expression and dialect rules.
  Original ECMAScript 303 MUST reach `pass` with `Var1 = 1`.
- [x] Before selecting transitions for an event received from a real
  SCXML child, run only that invocation's `<finalize>` in its owner's
  scope with the real event. The id-specific completion has the same
  rule. The compatibility completion alias and cancellation of a live
  SCXML child MUST NOT synthesize a second finalize. Keep the existing
  compatibility hooks for mock and unavailable children.
- [x] Carry the child session location, processor, and invocation ID on
  real child outputs. Resolve a reply addressed to a live direct child
  by session location. Dispatch an addressed delayed reply at its due
  time and retain cancellation by send ID. An invalid expression MUST
  raise `error.execution`. An unavailable address MUST raise
  `error.communication`.
- [x] Verify the three original charts on Docker VM through separate XML
  and saved SCJSON reads against settled SCION. Rerun the SoS controls and
  retain the legacy unavailable-child stop-finalize trace.
  See the [verification record](concepts/ERRATA.md#verification-for-errata-024-through-errata-026)
  for the SCION re-export adapter and limits.

[W3C executable content](https://www.w3.org/TR/scxml/#script) · [Finalize](https://www.w3.org/TR/scxml/#finalize) · [Session addressing](https://www.w3.org/TR/scxml/#SCXMLEventProcessor)
