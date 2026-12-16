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
| Java | — | Help text and unresolved XInclude match both conversion corpora. See the [preservation limits](../java/README.md#documentation-and-xinclude). |
| Go | Beta | Help text and unresolved XInclude match both conversion corpora. See the [preservation limits](../go/README.md#documentation-and-xinclude). |
| Swift | Beta | The CLI passed both converter corpora. See the [order, documentation and XInclude limits](../swift/README.md#converter-behavior). |
| C# | Beta | Help text and unresolved XInclude match both conversion corpora. See the [preservation limits](../csharp/README.md#documentation-and-xinclude). |
| Lua | Experimental | Help text and unresolved XInclude match both conversion corpora. See the [preservation limits](../lua/README.md#documentation-and-xinclude). |

PPTX import and export have their own conformance matrix. All nine maintained
implementations have local exchange and copied-fragment evidence. Installed
distribution packages and release publication remain open.
[PPTX language qualification](concepts/SCJSON-PPTX-03-CONCEPTS.md#3-language-qualification)

## Send delay (CONV-J)

Since CONV-J, canonical SCJSON omits `delay` from a `send` that has no
`delay` attribute, and keeps an explicit value such as `"0s"`
([CONV-J](concepts/SCJSON-CONV-00-CONCEPTS.md#conv-j-absent-and-explicit-send-delay)).
`"delay": null` means the same as no key. SCJSON written by earlier
converters carries `"delay": "0s"` on every `send` and cannot be told apart
from an authored `0s`; regenerate it from SCXML if the difference matters.

| Language | Unit | CONV-J status | Verified where |
|---|---|---|---|
| Python | converter, models, schema, XSD patch step | landed, verified | this repository's Windows checkout (`py/tests/test_send_delay.py`) |
| JavaScript | converter, TypeScript binding | landed, verified: `fixSendDefaults` (`js/src/converters.js`) no longer inserts `"0s"`; the published types (`dist/scjsonProps.d.ts`, emitted by `npm run build` from `js/src/scjsonProps.ts`) declare `delay: string \| null`. `uber_test.py --language javascript` reports no `delay` difference (460 tutorial charts, 3 `tests/conv_corpus` charts). Known gap, kept: the tracked legacy `js/types/scjsonProps.d.ts:614` still declares `delay: string;`. Nothing in `js/` references it, and no command regenerates it: the block that rendered it from `scjson_props.ts.jinja2` is commented out (`py/scjson/cli.py:259-262`). Regenerating or removing it is left as a decision | this repository's Windows checkout (`js/tests/converters.test.js`, Jest; `uber_test.py --language javascript`) |
| Ruby | converter, binding | landed, verified | docker-vm, offline scjson-convj:4be98f0-20261213 with candidate files, Ruby tests, both parity corpora and independent raw checks |
| Rust | converter, binding (both copies) | landed, verified | docker-vm, offline scjson-convj:4be98f0-20261213 with candidate files, Rust tests, both parity corpora and independent raw checks |
| Go | converter | landed, verified | Offline docker-vm scjson-convj:4be98f0-20261213. Native tests and 926 comparisons at `1b8fccf`. Independent CONV-J review of schema-valid delay values, including raw archives at `fd43528`. |
| Java | converter | landed, verified | Offline docker-vm scjson-convj:4be98f0-20261213. Native tests and 926 comparisons at `1b8fccf`. Independent CONV-J review of schema-valid delay values, including raw archives at `fd43528`. |
| C# | converter | landed, verified | Offline docker-vm scjson-convj:4be98f0-20261213. Native tests and 926 comparisons at `1b8fccf`. Independent CONV-J review of schema-valid delay values, including raw archives at `fd43528`. |
| Lua | converter | landed, verified | Offline docker-vm scjson-convj:4be98f0-20261213. Native tests and 926 comparisons at `1b8fccf`. Independent CONV-J review of schema-valid delay values, including raw archives at `fd43528`. |
| Swift | converter, binding (`scjson-swift`) | landed, verified | Offline docker-vm scjson-convj:4be98f0-20261213. Native tests, exact binding regeneration, 926 comparisons and independent checks of 958 sends at the pinned revision. |

The combined check on 2026-12-15 used `3b97a62` with Swift `e6445d5`.
In the offline docker-vm image, `py/uber_test.py` compared each writer on
three focused cases and 460 admitted tutorial cases. All 926 comparisons
per writer passed with no delay differences. The Python reference excluded
`tutorial/Tests/ecma/Custom/uscxml/test-enc-UTF8.scxml` for every writer.
The [pinned generation procedure](reproducible-generation.md) reproduced
all three schema copies, the four Python model variants and the maintained
bindings. All 47 comparisons matched in the integrated rebuild, including
fresh exports from both the original and regenerated models.
The canonical schema SHA-256 was
`725c955ed81d933fcbcf24b4ff536b35cc11f4439b2564dc3de92841c2ac4a24`.

Status values, from lowest to highest: "pending", "landed, unverified",
"landed, verified". When a language moves to "landed, verified", the
"Verified where" column records where it was verified (this repository's
Windows checkout, or the docker-vm image).

While a language is pending, its SCJSON output still carries
`"delay": "0s"`. This is a registered INV-6 exception, not a parity failure.
No release carries CONV-J until every row reads "landed", and every row
whose language can run reads "landed, verified".

### Recorded deviation from the W3C schema text

`py/gen_models.sh` removes `default="0s"` from the `send` `delay` attribute
in `xsd/scxml-module-external.xsd` and `xsd/scxml-external-strict.xsd`
(CONV-J-8, `py/patch_send_delay.py`). Without the change, the W3C strict
schema's own assertions reject a `send` that has `delayexpr` or
`target="_internal"` and no `delay`, because the default is applied before
the assertions run.

The local schemas also correct the `elseif` cardinality
(`patch_execution_order.py --xsd`). For strict XML validation,
`patch_processor_types.py --xsd` removes the `type="scxml"` defaults from
the `send` and `invoke` declarations only in `scxml-external-strict.xsd`.
This lets the assertions distinguish expressions from explicit conflicts.
The [processor compatibility rules](processor-compatibility.md) explain
how generation retains both canonical model defaults.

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
