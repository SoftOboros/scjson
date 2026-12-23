# SCJSON-PPTX-00 Concepts

**Document ID:** SCJSON-PPTX-00\
**Revision:** 0.3.0\
**Status:** Concepts ratified December 6, 2026

## §0 Authority policy

This document follows [Spec Before Code](https://github.com/SoftOboros/sbc/blob/main/docs/SBC-00-CONCEPTS.md). Sections 3–7, 9–10 and 12 govern the interchange. Section 8 assigns the remaining choices to phase contracts for ratification before their implementation. The [SCJSON semantic baseline](SCJSON-00-CONCEPTS.md) and [converter contract](SCJSON-CONV-00-CONCEPTS.md) govern the SCXML/SCJSON path throughout this work.

## §1 Purpose

Make PowerPoint an additional scjson interchange. An author can write tabular sheets, bubble diagrams, or both views in one deck. Either view can be ingested by itself and preserve authored positions. A recipient can recover the chart and its drawing metadata from a qualifying deck, edit supported layout fields and export again with either view.

PPTX conversion is in scope for every maintained scjson converter language. Python is the reference converter and owns scjson execution. PPTX conformance compares interchange data and supported edits across languages.

## §2 Starting evidence

iState has a locally qualified PowerPoint layout profile and an editable transition-sheet export. Application trials provide supplemental interoperability observations. The scjson release corpus uses repository-owned fixtures and pinned tutorial charts.

December 6 preflight at scjson `00b17a61dec41fda5ea33968f6ccde210f3462c4` ran the existing focused Python converter tests. The run covered ordered states and regions, executable child order and field names, mixed payloads, help text, typed metadata, includes, and the conversion corpus harness. It passed 405 tests. The Ruby corpus comparison skipped because the Ruby CLI was unavailable. The maintained-language run remains part of GATE-001 and GATE-006.

## §3 Glossary

| ID | Term | Meaning | Authority |
| --- | --- | --- | --- |
| TERM-001 | **Canonical chart** | A chart in scjson's canonical schema and converter representation. | As defined in [SCJSON-CONV-00 §3](SCJSON-CONV-00-CONCEPTS.md#section-3-canonical-definitions). Used without modification. |
| TERM-002 | **Tabular view** | An editable presentation of states, ordered transitions and their attributes as rows and columns. | Owned by this phase. |
| TERM-003 | **Bubble view** | An editable diagram of state shapes, labels, paths and continuation tags. | Owned by this phase. |
| TERM-004 | **Export baseline** | The saved chart and authored positions identified at export, with enough information to read edits in sheet coordinates. | Adapted from iState's layout export baseline. scjson owns the proposed portable encoding. |
| TERM-005 | **Layout edit** | A change to a supported authored position or placement field on a matched object. | As defined for editor metadata in [CONV-G](SCJSON-CONV-00-CONCEPTS.md#conv-g-extension-metadata-registry-and-optional-schemas). Adapted to include placement specific to a view. |

## §4 Source of truth

| Concern and relationship | Upstream authority | Local representation | Mutation rights | Divergence policy | Consumer | Conformance owner |
| --- | --- | --- | --- | --- | --- | --- |
| Chart semantics and SCXML codec · represent | SCXML and SCJSON-00/CONV-00 | Canonical SCJSON payload | Existing semantic and converter authorities | Existing schema, normalization and order rules govern | scjson and iState | Existing converter corpus |
| Authoring metadata · compose | CONV-G optional catalog and registered producer fields | Shared chart geometry and view-specific layout | Field owner defines meaning. This phase defines the PPTX mapping. | Preserve unsupported and unknown fields in the baseline. Version new mappings. | scjson and iState | Converter and product suites |
| Package and visual mapping · own | scjson PPTX contract | Versioned package, logical identifiers and editable PowerPoint objects | scjson owns codec, diagnostics and interchange conformance | Unsupported features follow the published capability matrix | Any scjson consumer | PPTX corpus and native Office trial |
| Document resolution, save and DRC · compose | iState and the chart owner | Host supplies authorized documents and applies reviewed edits | iState owns access, revision, DRC and writes. Chart owners own content. | The standalone codec consumes supplied data and returns values and diagnostics. | iState and other hosts | iState acceptance |

## §5 Output selection

The writer MUST accept tabular, bubble, or both. One deck containing both MUST share one canonical chart baseline and identify each occurrence by its view. An author MAY also generate each view as a separate deck. The reader MUST ingest a qualifying deck with either view alone or both. A partial extracted package MAY support preview against a known source. A result claiming a complete chart MUST establish that its baseline is complete.

Output selection, profile identifiers and the versioned package contract use **Standards Action**. A caption, slide name, row number, native shape ID or slide index MUST NOT serve as the logical identity.

## §6 View and position contract

- **Both views.** Carry the same saved chart and full authored positional metadata, including geometry for a view omitted from the deck. Preserve units, coordinate frame, exact saved values and explicit versus inherited status on a no-op. Publish a per-view table of editable properties and their owners. A property the format can carry but cannot edit MUST survive unchanged. Report unsupported or ambiguous edits by property before apply.
- **Tabular.** Identify each editable row independently of its physical slot. Preserve authored table placement, column and row layout, and row or label placement in table coordinates. Moving a row changes presentation order. Canonical transition order remains the saved order. Shared chart coordinates MUST survive ingestion from a table-only deck. A change to a registered coordinate cell maps to the same shared geometry field that a corresponding bubble edit would change.
- **Bubble.** Use editable state shapes, labels and line or cubic paths. Preserve state positions, label origins, ordered path points, attachment intent and tag boxes in their own sheet frames. Authored table layout MUST survive ingestion from a bubble-only deck. A group transform that preserves sheet-local coordinates is a no-op.
- **Transitions and links.** A targetless transition carries no destination or synthetic self-loop. Preserve a true self-loop as a distinct case. Preserve branch order, target order and invocation. Both views can paginate. A continuation pair identifies one logical branch and two sheet roles. Resolve links using logical sheet identities after reorder. An intentionally omitted partner leaves the tag caption available. A missing peer in a claimed complete pair requires a diagnostic.
- **Edits in both views.** Distinct view-specific positions can coexist. Equal edits to a shared coordinate converge. Different changes to the same property require review. Slide order grants no precedence.

The [optional metadata catalog](../schemas/other_attributes/README.md) remains the registration surface for shared authored metadata. The package baseline owns derived slide frames and native-object bindings. Export and no-op import MUST preserve the distinction between derived and authored positions.

## §7 Round-trip contract

1. Export from validated canonical SCJSON. An intact portable deck MUST recover the canonical chart and authored layout on an unedited import. Preserve unknown extension data and exact key spelling. Canonical comparison follows CONV-00, including its existing XML normalization.
2. Ingest without executing embedded chart scripts or resolving new references. Match the export baseline before interpreting edits. A host can supply a current chart for three-way comparison. Return recovered data, proposed field changes and diagnostics. The host controls saves.
3. Apply accepted layout changes only. Preserve transition order, guards, actions, targets, invocation and executable child order. A visible edit of chart-derived wording requires review. If identical transition siblings cannot be matched uniquely, withhold their edits.
4. The export baseline MUST support standalone recovery from an intact qualifying deck. Agree its package encoding and integrity checks before implementation. Missing or damaged baseline data MUST NOT yield an inferred executable chart.
5. Re-export from recovered SCJSON and its authored metadata with a different view selection. The original PPTX MUST be unnecessary. Preserve accepted layout, unaffected positions and behavior. A repeat preview MUST yield zero additional changes. Host acceptance owns write counts for no-op and refused imports.

## §8 Phase decisions

| Concepts decision | Disposition | Owning phase |
| --- | --- | --- |
| PCDN-SCJSON-PPTX-00-001 | Deferred wire design. The ratified contract requires complete recovery from an intact qualifying deck. | [01 Package and identity](SCJSON-PPTX-01-CONCEPTS.md) |
| PCDN-SCJSON-PPTX-00-002 | Deferred field mapping. Either view now requires positional preservation for both views. | [02 Views and layout edits](SCJSON-PPTX-02-CONCEPTS.md) |
| PCDN-SCJSON-PPTX-00-003 | Deferred qualification and adoption. Exact supported profiles, platform coverage and legacy deck treatment require evidence. | [03 Qualification](SCJSON-PPTX-03-CONCEPTS.md) |

## §9 Invariants

| ID | Invariant | Verification |
| --- | --- | --- |
| INV-SCJSON-PPTX-1 | Existing SCXML and SCJSON entry points MUST retain their behavior, schema, generated model shapes, normalization and supported error outcomes. Format selection MUST isolate the optional PPTX path. | Before/after existing conversion corpus and maintained converter parity. |
| INV-SCJSON-PPTX-2 | Either view MUST preserve authored layout from both views. An edit MUST change only the matched and accepted field. | Cross-view replay with exact metadata and a position-only diff. |
| INV-SCJSON-PPTX-3 | Layout I/O MUST preserve executable content and order. | Canonical comparison excluding accepted layout fields, plus controlled execution comparisons where supported. |
| INV-SCJSON-PPTX-4 | A link and layout edit MUST resolve against logical chart, object, branch and sheet identity. Unresolved identity MUST yield a diagnostic. | Reorder, paste, duplicate, missing partner and stale baseline controls. |
| INV-SCJSON-PPTX-5 | Unchanged or ambiguous input MUST yield zero inferred edits. | Repeat cycles and negative native controls. |

Registration policy for these invariants is **Standards Action**.

## §10 Implementation boundaries

Use existing scjson models, validation and canonical comparison as the common seam. Put the PPTX codec and its dependencies behind the explicit format entry point. Keep versioning, package traversal and coordinates in scjson. Keep account binding, document resolution policy, preferences, persistence and DRC in the host. Compare the existing iState results with the scjson implementation before changing the product's writer or reader.

## §11 Non-goals

1. **NONGOAL-001** — Author executable charts from arbitrary or untagged PowerPoint drawings.
2. **NONGOAL-002** — Replace the existing converter or change canonical SCXML serialization to fit a deck.
3. **NONGOAL-003** — Own application charts, their layout or DRC workflows, or reusable iState style decks.

## §12 Acceptance and burn-down

- [ ] `GATE-001` — Concepts ratification recorded in §15. Ratify the applicable phase contracts and resolve their decisions before implementation. Pin the existing SCXML/SCJSON tools and corpus. Record accepted skips, normalization and the before-change receipt.
- [ ] `GATE-002` — Establish a focused PPTX corpus alongside the existing corpus. Include authored positions in both views, a state move, targetless and self-loop cases, ordered siblings with shared endpoints, off-slide paths, an invocation and unknown metadata. Pin source and deck hashes.
- [ ] `GATE-003` — Emit, save, reopen and ingest tabular-only, bubble-only and combined decks in desktop PowerPoint. Compare chart and both layouts against the baseline. Extract either view with the complete baseline in one case and verify the missing-baseline diagnostic in another.
- [ ] `GATE-004` — Move a table row, edit a shared coordinate cell, and ingest. Re-export as bubble and then tabular. Move a state bubble and a handle or paired tag, ingest, and re-export as tabular and then bubble. Compare shared positions and both views' saved layout after each pass. Test agreeing and conflicting shared coordinate edits in one deck. A second import MUST yield zero changes.
- [ ] `GATE-005` — Verify identity after native slide reorder and cross-deck paste. Refuse duplicated or missing partners, stale behavior and indistinguishable reorders. Preserve branch order and targetless transitions in both views. Follow both ends of tested pairs in reopened slideshows.
- [ ] `GATE-006` — Rerun the existing SCXML → SCJSON → SCXML corpus, reverse checks and maintained-language parity against the pinned receipt. Exercise the original CLI/API without Office dependencies. Feed recovered SCJSON from both PPTX views through the existing SCXML path and compare under its existing normalization.
- [ ] `GATE-007` — For every maintained converter language, prove PPTX import and export against the same corpus and exchange decks with the Python reference in both directions. Record a separate result for each implementation, installed artifact, and view. [Language qualification](SCJSON-PPTX-03-CONCEPTS.md#3-language-qualification)

## §13 References

[SCJSON-CONV-00](SCJSON-CONV-00-CONCEPTS.md) · [Compatibility](../COMPATIBILITY.md) · [Focused conversion corpus](../../tests/conv_corpus/README.md) · [Order control](../../py/tests/test_state_order_interchange.py) · [Errata](ERRATA.md)

## §14 Handoff

Ratify phase 01 before implementation of the package and identity scheme. Phase 02 uses those identities to define layout recovery. Pin the existing converter baseline in phase 03 before the first implementation change. Complete phase 03 with the converter regression and PPTX exchange receipts for every maintained language. The host coordinates its own adoption.

## §15 Change log

### 0.1.0 — 2026-12-06 — drafted

**Author:** Codex\
**Change kind:** scope\
**Touches:** none\
**Summary:** Drafted two selectable, independently ingestible PPTX views and the existing-converter regression gate.

#### Rationale

Prior native trials established editable export and link survival. The scjson phase adds portable import and cross-view geometry preservation. The existing SCXML/SCJSON mechanism supplies the canonical baseline.

### 0.3.0 — 2026-12-06 — scope clarification

**Author:** Ira Abbott (scope), recorded by Codex\
**Change kind:** scope\
**Touches:** Language conformance and fixture ownership\
**Summary:** Require PPTX conversion proof for all maintained converter languages. Application charts remain supplemental evidence outside scjson.

### 0.2.0 — 2026-12-06 — ratified

**Author:** Ira Abbott (ratifier)\
**Change kind:** scope\
**Touches:** none\
**Summary:** Ratified the scjson interchange concepts and assigned the detailed decisions to phases 01–03.

#### Rationale

The owner approved the concepts in the interchange chat with “RATIFIED” and requested phase docs. The adopted behavior is selectable tabular and bubble output, ingestion from either view with positional preservation, and independent qualification against the existing SCXML/SCJSON baseline. The package, editable properties and conformance profiles have their own phase decisions.
