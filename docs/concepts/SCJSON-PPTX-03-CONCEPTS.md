# SCJSON-PPTX-03 Qualification

**Document ID:** SCJSON-PPTX-03\
**Revision:** 0.10.0\
**Status:** The nine maintained PPTX implementations are integrated in a qualified local source candidate. Installed-package and release qualification remain open.

## §0 Authority

[SCJSON-PPTX-00](SCJSON-PPTX-00-CONCEPTS.md) owns the overall acceptance boundary. Use the ratified [package](SCJSON-PPTX-01-CONCEPTS.md) and [layout](SCJSON-PPTX-02-CONCEPTS.md) profiles as the expected behavior. This phase owns the test matrix, evidence and cutover recommendation. [CONV-I](SCJSON-CONV-00-CONCEPTS.md#conv-i-language-propagation-corpus-and-reference-gates) governs existing conversion parity and normalization.

## §1 Existing SCXML and SCJSON baseline

Pin the scjson revision, toolchains, core schema and generated model artifacts, corpus inventory, expected outputs, normalization and known skips before implementation. Use the existing Python reference, focused conversion corpus and maintained-language harness. Capture source and result hashes and command outcomes. The focused Python preflight on December 6 passed 405 cases with one Ruby skip. It is one input to this receipt.

Repeat the same baseline runs after the PPTX work, including a run of the original CLI without the optional Office dependencies installed. Compare normalized SCJSON with canonical ordered arrays intact. Retain existing SCXML validation and normalization rules. Detect any changed refusal, changed normalization, new skip, missing fixture or changed canonical result and reconcile it against the governing converter contract before accepting the candidate. Run execution controls where the existing CONV/SCION contract supports them.

## §2 Independent PPTX corpus

Keep small neutral fixtures in a dedicated PPTX corpus. Use authored positions in both views, with examples of omitted values and explicit values equal to defaults. Record expected fields and edits directly from the source or known test action. The writer's own baseline alone does not establish that a native edit was read correctly. Application trials are supplemental evidence held with the application. The common scjson corpus uses neutral fixtures and pinned tutorial charts.

| Case | Operation | Required evidence |
| --- | --- | --- |
| Standalone recovery | Export table only, bubble only and both. Save and reopen in desktop PowerPoint, then ingest each without the source chart. | Same canonical chart and authored layout for both views. Recover from an extracted single view only when it still carries the complete baseline. |
| Table edit | Move a row, change an authored table extent and edit one X or Y cell. Save, ingest, export bubble, ingest again, then export the table. | Correct shared state position and table layout, preserved bubble path and tag values, unchanged canonical transition order, zero further edits. |
| Bubble edit | Move one bubble and edit a Bézier control or tag on a framed sheet. Save and ingest, then export tabular, ingest again and export bubble. | Correct state and branch positions at each step, preserved table geometry, zero further edits. |
| Both views | Make matching edits to a shared coordinate, then different edits in a separate copy. Add an independent label move. | Matching edits converge. The differing values appear together for review. The unrelated move can be accepted independently. |
| Identity and links | Reorder every slide, copy to another deck, duplicate a tag or row, remove a required partner, remove a baseline, and test stale or indistinguishable siblings. | Record which metadata PowerPoint retained. Follow both directions of every tested link in the reopened slideshow. Confirm each refusal returns no inferred edits for its disputed scope. |
| Transition semantics | Use a neutral fixture with ordered guarded branches, a targetless transition, an explicit self-loop, and an invocation declaration. | Canonical counts and order, complete transition identity, invocation data, and paired tags where the views split sheets. |
| SCXML boundary | Return recovered SCJSON from table and bubble cycles through the existing SCJSON → SCXML → SCJSON path. | Established normalization, executable content and parity unchanged. Check registered layout metadata against the exact representation admitted by the existing converter. |

For every native case record the PowerPoint version/build, deck before and after save, package hash, accepted field list, independent layout readback, link outcomes and diagnostics. Record unsupported editable topologies separately from baseline-preserved features. Self-loops, multi-target routes, nonzero legacy curves and additional Office versions receive their own profile entries as evidence becomes available.

### Tutorial coverage

The tutorial submodule is pinned at `a442d41ed4ba7b2fbb421699591e581ef538d55a`. It has 21 SCXML files in `tutorial/Examples` (18 Qt and 3 StateCharts) and 440 in `tutorial/Tests`. The December 6 Python converter run (`python -B py/uber_test.py <output> --language python`) matched 460 SCJSON and 460 XML outputs against the canonical comparison, including all 21 examples. The harness retained its known refusal of `Tests/ecma/Custom/uscxml/test-enc-UTF8.scxml` for a root-level transition outside the SCXML grammar. This run provides Python converter evidence.

The Python PPTX commands ran all 21 tutorial examples in all three modes. The 63 decks recovered exact SCJSON bytes and returned zero layout changes before and after save and reopen in PowerPoint 16.0 build 20228. The native decks retained 1,860 continuation destinations. The separate authored-layout fixture verified accepting a Bézier handle, outgoing tag, and label move while a wording edit stayed in review. [Tutorial and authored-layout results](../../tests/pptx_corpus/tutorial/README.md)

Complete the native edit matrix by topology for the release profile. Tutorial evidence includes readback of rendered objects and saved navigation destinations. The native edit fixture covers an intact frame, a mixed line and cubic, an outgoing label and a paired tag. Multi-target edits and cross-deck paste controls through the final entry point remain open. Use the W3C and custom test files for the existing converter baseline and for targeted cases the teaching examples lack.

## §3 Language qualification

Use the converter inventory from the [existing parity harness](../../py/uber_test.py). The SCXML ↔ SCJSON receipts establish the converter baseline. Keep a separate PPTX status for each implementation.

| Language or implementation | PPTX import | PPTX export | Qualification |
| --- | --- | --- | --- |
| Python | Implemented | Implemented | Local reference evidence |
| JavaScript / TypeScript | In source candidate | In source candidate | Node and desktop PowerPoint local evidence |
| Ruby | In source candidate | In source candidate | Ubuntu CLI and desktop PowerPoint local evidence |
| Rust | In source candidate | In source candidate | Linux CLI and desktop PowerPoint local evidence |
| Java | In source candidate | In source candidate | Ubuntu CLI and desktop PowerPoint local evidence |
| Go | In source candidate | In source candidate | Ubuntu CLI and desktop PowerPoint local evidence |
| Swift | In source candidate | In source candidate | Ubuntu CLI and desktop PowerPoint local evidence |
| C# | In source candidate | In source candidate | Linux CLI and desktop PowerPoint local evidence |
| Lua | In source candidate | In source candidate | Ubuntu CLI and desktop PowerPoint local evidence |

For each implementation, exercise its public import and export in all three modes. Run its own round trip, import a reference deck, and have the Python reference import a deck it produced. Share the pinned PowerPoint-edited specimens for geometry, reordered links, and paste/refusal controls. Compare canonical SCJSON, supported layout fields, order, link destinations, diagnostics, and repeat-import changes. Record the exact implementation and installed artifact, corpus revision, and desktop build for native trials. Compare the recovered chart and measured output. Equivalent decks can have different serialized bytes.

Qualification runs through each language's public native converter. If a future adapter delegates to another implementation, record its evidence under the adapter and that implementation. [Parallel work and exchange smoke](../../tests/pptx_corpus/interop/README.md)

The first wave uses three native converters in separate worktree branches. Each passed the neutral chart and 21 pinned tutorial examples against the Python reference in tabular, bubble, and combined modes, with 132 exports and 264 imports per lane. Each also passed the shared authored-coordinate and admission checks and recovered the retained Office-edited route, tag, and label. PowerPoint saved and reopened decks from all three writers. Rust and C# CLI execution evidence uses Ubuntu 24.04. The remaining native paste, reorder, live navigation, and installed-package cases stay in the release matrix.

The second wave adds Go, Swift, Java, Ruby, and Lua from independent Ubuntu 24.04 WSL CLIs. Each passed the same 22-chart matrix in tabular, bubble, and combined modes in both directions with the pinned Python reference. The matrix recorded 660 exports and 1,320 byte-identical recoveries overall, including same-implementation controls. Every no-edit import returned an empty layout review.

Each port passed the shared authored-coordinate and baseline admission checks and its existing converter tests. Each recovered the saved Office-edited Bézier handle, output tag, and outgoing label, with the caption edit recorded in review. Python re-imported each combined re-export with an empty review. Windows desktop PowerPoint 16.0 build 20228 saved and reopened the neutral fixture in all three views. The bubble and combined decks also passed after a desktop slide reorder. Both readers recovered the canonical chart with empty layout reviews. Independent readback verified the reciprocal saved slide targets after reopening.

In PowerPoint 16.0.20228.20158, a single clipboard paste of each Python-reference slide block into its own fresh deck retained all tagged object identities and both reciprocal links. Both tag jumps landed on the intended copied slide in each saved presentation's live slideshow. PowerPoint dropped the presentation-level baseline in both copies. All 126 importer checks passed across the nine readers and two specimens. Fragment review required the exact source baseline, the current chart, and the explicitly selected object IDs. Wrong instances and same-instance baselines with different digests were refused before output. With matching context, each reader returned selected scope and an empty layout review without writing chart output in review-only mode. Explicit chart output preserved the supplied chart's content. Pasting slides individually and installed distribution packages remain separate qualification cases.

### Source readiness

The integrated source preserves the qualified Python reference and all eight native port revisions. The local integration smoke repeated 48 exports and 96 imports using the three delivery modes and the previously built native CLI artifacts. The standard Python SCXML and SCJSON conversion commands also round-tripped with the optional PPTX dependency blocked. [Source and evidence hashes](../../tests/pptx_corpus/interop/qualification.json)

The source pin includes the tested Swift revision. Further automatic state sizing and wide-sheet continuation placement require their own renderer qualification.

## §4 Cutover

Qualify the scjson codec independently before product adoption. Compare its results with the existing iState exports and layout imports for equivalent supported cases. Keep prior iState deck profiles identifiable and test reading them through their existing path. Introduce the new format as an explicit opt-in when its acceptance is recorded. Account access, host writes and DRC stay under iState authority. Mark the concepts burn-down gates only when their recorded evidence matches the applicable ratified profile.

### Publication work

1. The general renderer and explicit Python PPTX entry point now cover tabular, bubble, and combined decks. The remaining native edit matrix sets the supported release scope. [Command guide](../../py/README.md#powerpoint-interchange)
2. Complete the neutral and tutorial PPTX corpus across the maintained languages and rerun the existing converter baselines. Record the exact source revision, tutorial revision, installed package artifact, PowerPoint build, and supported profiles for each release candidate.
3. Update the scjson user guide and package changelog with real commands, one runnable example for each view, the editable field matrix, and behavior for pasted fragments. Explain that a single-view deck embeds the complete chart and both layouts. Document iState's opt-in and compatibility in its README and API guide when the host behavior is verified.
4. Build and smoke-test a clean installation of each release artifact. Follow each language's package workflow. Update Softoboros's package pins when it adopts a qualified release.

## §8 Decisions

- **PCDN-SCJSON-PPTX-03-001** — Approved independent SCXML/SCJSON and PPTX regression tracks. Record the exact converter, corpus and desktop PowerPoint pins in the corresponding receipts.
- **PCDN-SCJSON-PPTX-03-002** — Approved explicit adoption after qualification. Legacy iState layout decks retain their current reader. Export-only transition-sheet decks can be regenerated from the saved chart to add the portable baseline.

## §12 Acceptance

- [ ] `GATE-001` — Ratify the matrix and record the before-change converter receipt.
- [ ] `GATE-002` — Pass both independent PPTX view cycles, the combined-view conflict case, native reorder and copy/paste controls, and the neutral transition-semantics cases.
- [ ] `GATE-003` — Match the before/after SCXML and SCJSON receipts and pass both recovered-view SCXML cycles.
- [ ] `GATE-004` — Record PPTX import and export qualification for every maintained converter, including cross-import in both directions against the reference. Record supported profiles, skips and remaining limitations. Host adoption has its own acceptance.

## §15 Change log

### 0.1.0 — 2026-12-06 — drafted

**Author:** Codex\
**Change kind:** scope\
**Touches:** none\
**Summary:** Proposed native PowerPoint round trips and a pinned SCXML/SCJSON regression gate.

#### Rationale

An editable export with working links establishes one leg. The acceptance evidence must also recover the exact canonical chart and accepted positions through both representations and show that the original converter still produces its established results.

### 0.2.0 — 2026-12-06 — ratified

**Author:** Ira Abbott (ratifier)\
**Change kind:** scope\
**Touches:** none\
**Summary:** Ratified independent regression tracks and the compatibility policy for adoption.

#### Rationale

The owner ratified the combined walkthrough. scjson qualification precedes an iState adoption decision. Before-and-after evidence governs the existing converters.

### 0.3.0 — 2026-12-06 — coverage and publication review

**Author:** Codex\
**Change kind:** evidence and planning\
**Touches:** Tutorial coverage and release documentation\
**Summary:** Recorded the tutorial inventory, linked the existing fixture receipts, and listed the remaining release and host work.

### 0.4.0 — 2026-12-06 — tutorial execution

**Author:** Codex\
**Change kind:** execution evidence\
**Touches:** Tutorial coverage and Python entry point\
**Summary:** Recorded 63 tutorial round trips and native route, tag, and outgoing label evidence for the general Python CLI.

### 0.5.0 — 2026-12-06 — supplemental application execution

**Author:** Codex\
**Change kind:** execution evidence\
**Touches:** Supplemental application evidence\
**Summary:** Recorded six application view combinations, preserved branch semantics, and native paired-tag outcomes. The evidence is held outside scjson.

### 0.6.0 — 2026-12-06 — scope clarification

**Author:** Ira Abbott (scope), recorded by Codex\
**Change kind:** scope\
**Touches:** Cross-language qualification and fixture ownership\
**Summary:** Apply PPTX import and export qualification to all maintained converter languages. Keep application-specific test material outside scjson and separate host adoption from converter acceptance.

### 0.7.0 — 2026-12-06 — first language wave

**Author:** Codex\
**Change kind:** execution evidence\
**Touches:** JavaScript/TypeScript, Rust, and C# PPTX status\
**Summary:** Recorded local implementations and shared Python exchange coverage. Installed-artifact and remaining native release checks continue under the existing acceptance matrix.

### 0.8.0 — 2026-12-06 — second language wave

**Author:** Codex\
**Change kind:** execution evidence\
**Touches:** Go, Swift, Java, Ruby, and Lua PPTX status\
**Summary:** Recorded the five native CLI implementations, the 22-chart exchange matrix, authored layout and baseline admission coverage, and desktop PowerPoint save, reopen, and slide reorder controls.

### 0.9.0 — 2026-12-06 — native clipboard paste

**Author:** Codex\
**Change kind:** execution evidence\
**Touches:** Native slideshow navigation and copied-fragment admission\
**Summary:** Recorded the two PowerPoint clipboard specimens, live reciprocal navigation and matching-baseline admission across the nine local readers.

### 0.10.0 — 2026-12-06 — integrated source candidate

- Author — Codex
- Change kind — source and evidence pin
- Touches — All nine PPTX implementations and the nested Swift revision
- Summary — Recorded the integrated source and repeated exchange smoke. Installed-package qualification and product cutover remain open.
