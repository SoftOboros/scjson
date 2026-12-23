<p align="center"><img src="../scjson.png" alt="scjson logo" width="200"/></p>

# Converter Compatibility Matrix

Agent Name: documentation-compatibility  
Part of the scjson project.  
Developed by Softoboros Technology Inc.  
Licensed under the BSD 1-Clause License.

This page summarises the current state of cross-language compatibility for the
`scjson` converters. The Python CLI remains the canonical implementation; all
other agents are validated by comparing their output against Python with
`py/uber_test.py`.

Status tiers:

- **Canonical** – serves as the reference implementation.
- **Parity** – passes the tutorial corpus via `uber_test.py` and matches Python
  output after normalisation.
- **Beta** – feature complete for day-to-day usage but pending full parity
  validation; expect occasional mismatches in the long tail of test vectors.
- **Experimental** – minimal support, primarily for exploration or future work.

| Language | Status | Notes |
|----------|--------|-------|
| Python | Canonical | Baseline for all diffs. |
| JavaScript | Parity | Passes tutorial corpus after normalisation. |
| Ruby | Parity | Passes tutorial corpus after normalisation. |
| Rust | Parity | Passes tutorial corpus after normalisation. |
| Java | Parity | Uses the [SCION](https://www.npmjs.com/package/scion) reference runner; passes tutorial corpus after normalisation. |
| Go | Beta | CLI stabilised; parity audit in progress. |
| Swift | Beta | CLI stabilised; parity audit in progress. |
| C# | Beta | CLI stabilised; parity audit in progress. |
| Lua | Experimental | Minimal subset converter. |

PPTX import and export have their own conformance matrix. In this release only
the Python package implements them, behind the optional `pptx` extra. The other
maintained implementations' PPTX work has local exchange and copied-fragment
evidence on separate branches and is not part of this release. Installed
distribution packages and release publication remain open.
[PPTX language qualification](concepts/SCJSON-PPTX-03-CONCEPTS.md#3-language-qualification)

## Test Harness

Run the compatibility sweep locally with:

```bash
cd py
python uber_test.py
```

You can target a single implementation with `-l` (for example `-l java`). The
harness prints a summary of mismatching files and writes detailed output under
`uber_out/` for inspection.

## Behavioural Reference

Operational behaviour (event execution traces) is validated against [SCION](https://www.npmjs.com/package/scion). The
Python documentation engine and the Java runner proxy to [SCION](https://www.npmjs.com/package/scion)’s CLI, ensuring
consistent semantics for the canonical examples. See `docs/TODO-ENGINE-PY.md`
for outstanding integration work.

See also
- User guide (Python engine): `docs/ENGINE-PY.md`
- Architecture & in-depth reference (Python): `py/ENGINE-PY-DETAILS.md`

## Python Engine vs [SCION](https://www.npmjs.com/package/scion) — Feature Support

The table below summarizes the current Python engine feature coverage relative to the [SCION](https://www.npmjs.com/package/scion) (Node) reference and highlights any nuanced differences that matter for compatibility.

| Area | Python Engine | [SCION](https://www.npmjs.com/package/scion) (Node) | Notes / Compatibility |
|------|---------------|--------------|-----------------------|
| Execution algorithm | Macro/microstep with quiescence | Same | Equivalent semantics |
| Transition selection | Document order; multi-token, `*`, `error.*` | Same | Equivalent |
| Condition evaluation | Sandboxed Python datamodel (`safe_eval`) or ECMAScript normalizer (M1P6 G2) | JS datamodel | ECMAScript expressions normalized to Python before `safe_eval`; inadmissible forms → `error.execution` |
| Executable content | assign, log, raise, if/elseif/else, foreach, send, cancel, script | Same | Equivalent; `script` executes the admitted ECMAScript subset (M1P6 D-M1P6-2) when `datamodel="ecmascript"` |
| `script` blocks | Executes admitted ECMAScript subset (assign + if) | Executes JS | Equivalent for admitted forms (D-M1P6-2); inadmissible forms emit `error.execution` per D-M1P6-8 |
| History | Shallow + deep | Same | Equivalent; deep restores exact descendant leaves |
| Parallel completion | Region done → parent done | Same | Equivalent ordering |
| Done events | `done.state.*`, `done.invoke*` | Same | Equivalent; see invoke ordering notes |
| Error events | `error.execution` (push-front) + generic `error` alias; `error.communication` (tail) | Emits error types | Python adds generic `error` alias for charts listening to `error.*` |
| Event matching | Exact, `*`, `error.*` prefix | Same | Equivalent |
| Timers | Deterministic via `advance_time` | Runtime timers | Python supports control tokens `{ "advance_time": N }` in event streams |
| External send targets | Not supported (emit `error.communication`) | Supports SCXML I/O processors | Expected difference; external processors out of scope |
| Invoke types | `mock:immediate`, `mock:record`, `mock:deferred`, `scxml`/`scjson` child | SCXML child, external processors | Equivalent for child machines; external processors out of scope |
| Parent↔child I/O | `#_parent`, `#_child`/`#_invokedChild`, `#_<id>` | Same | Equivalent |
| Finalize semantics | Runs in invoking state; `_event` = `{name,data,invokeid}` | Same | Equivalent |
| Invoke ordering | Modes: `tolerant` (default), `strict`, `scion` | N/A | `scion` mode aligns `done.invoke` ordering with [SCION](https://www.npmjs.com/package/scion) (generic before id-specific, push-front) |
| Step-0 normalization | Compare tooling strips step-0 noise | N/A | Reduces diffs due to initial transitions visibility |

---

## ECMAScript Datamodel Admission (M1P6 G2)

The Python engine now admits `datamodel="ecmascript"` alongside the default `python` datamodel.
ECMAScript expressions and `<script>` bodies are normalized to Python by the
`ecmascript_normalizer` module before evaluation.

**Admitted ECMAScript subset (D-M1P6-2):**

| JS form | Python equivalent |
|---------|------------------|
| `&&` | `and` |
| `\|\|` | `or` |
| `!` | `not ` |
| `===` | `==` |
| `!==` | `!=` |
| `true` / `false` | `True` / `False` |
| `null` / `undefined` | `None` |
| `parseInt(x)` / `parseInt(x, r)` | `int(x)` / `int(x, r)` |
| `String(x)` | `str(x)` |
| `Number(x)` | `float(x)` |
| `'str' + intVar` | `'str' + str(intVar)` (JS coercion) |
| `{key: val}` (object literal) | `{"key": val}` (Python dict) |
| `// comment` / `/* ... */` | stripped before evaluation |
| `if (cond) { ... }` (script only) | `if cond:\n    ...` |

**_event binding:** When `datamodel="ecmascript"`, the `_event` object exposes
`.name` and `.data` in condition and expression contexts.

**Inadmissible forms** (`=>`, `new`, `typeof`, `for`, `while`, `class`, template
literals, etc.) raise `ECMAScriptNormalizationError` with diagnostic
`"unsupported-ecmascript"` and cause the engine to emit `error.execution` per
D-M1P6-8.

**Verified against:** the Alex Z tutorial Dining Philosophers machine
(`tutorial/Examples/StateCharts/DiningPhilosphersProblem/machine_dining_philosphers.scxml`)
with five parallel philosopher child machines loading correctly and entering
their initial `Thinking` state.

---

Note on time-step emission
- The Python engine does not emit a synthetic trace step by default when an `{"advance_time": N}` control token is processed. Use `--emit-time-steps` when timer-driven changes must be visible even without a subsequent external event.

---

Back to
- User guide: `docs/ENGINE-PY.md`
- Architecture & reference: `py/ENGINE-PY-DETAILS.md`
- Project overview: `README.md`
## Navigation

- This page: Compatibility Matrix
  - [Status Tiers](#status-tiers)
  - [Test Harness](#test-harness)
  - [Behavioural Reference](#behavioural-reference)
  - [Python Engine vs SCION — Feature Support](#python-engine-vs-scion--feature-support) ([SCION](https://www.npmjs.com/package/scion))
- Python Engine User Guide: `docs/ENGINE-PY.md`
- Python Architecture & Reference: `py/ENGINE-PY-DETAILS.md`
- Project Overview: `README.md`
