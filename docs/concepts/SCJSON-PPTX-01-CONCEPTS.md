# SCJSON-PPTX-01 Package and identity

**Document ID:** SCJSON-PPTX-01\
**Revision:** 0.4.0\
**Status:** Phase contract ratified December 6, 2026. Python package codec implemented. Native evidence covers PowerPoint 16.0 build 20228.

## §0 Authority

[SCJSON-PPTX-00](SCJSON-PPTX-00-CONCEPTS.md) governs recovery, preservation and the division of ownership. This phase owns the package and identity contract proposed below. [SCJSON-CONV-00](SCJSON-CONV-00-CONCEPTS.md) owns canonical chart conversion. iState owns access, document resolution and write authority.

## §1 Package

Use a single versioned, namespaced custom XML part reachable through an OPC relationship from the presentation. Put the manifest and UTF-8 canonical SCJSON payloads there. Let the normal PowerPoint engine manage slides, shapes, tables and slide hyperlink relationships. A deck with one view carries the complete baseline. A deck with both shares it.

| Manifest section | Required content |
| --- | --- |
| Format and instance | Profile version, export instance ID, declared complete or selected scope, output views, root chart IDs. |
| Charts | Stable document ID within the package, exact saved SCJSON payload and its digest, source revision if supplied by the host, and the resolved relative invoke bindings supplied at export. |
| Positions | Original authored values and presence, view frames and relevant baseline observations required by [phase 02](SCJSON-PPTX-02-CONCEPTS.md). Native slide numbers are observations only. |
| Objects and pairs | Object key, owning chart, view, sheet, object role and logical host. A cross-sheet pair includes both sheet IDs and roles. A manifest declares intentional omissions. |

The first encoding uses UTF-8 JSON bytes in a base64 XML payload with a SHA-256 digest over those bytes. The digest checks identity between export and import. A host supplies authorization and any authenticity check needed to apply a change. Portable export explicitly discloses that chart data, guards, scripts and authored layouts travel with the deck. A package can include only the chart data or referenced documents supplied by the caller.

## §2 Identifiers and order

- Each native shape or table must carry the export instance, view, sheet and object identity. A row carrying an editable item has a row identifier in an editable identity cell so it moves with the rest of the row. Use the cell as a locator and validate it against the manifest.
- A state resolves by its owning document and scoped state path. A transition resolves by source and original zero-based ordinal within the reviewed baseline. Preserve branch targeting by the reviewed target ordinal and ID. For order-sensitive siblings, validate the saved sibling order before interpreting the ordinal on a current chart.
- Pair identity is scoped to the export instance and includes chart, view, transition branch and the two sheet roles. An invocation reference is a separate link class and carries its resolved document and caller identity. Distinct transitions sharing endpoints remain distinct.
- Compute editable object references and slide hyperlinks from emitted sheets. After reopen, identify slides through their logical sheet IDs. Rebuild native links against the emitted targets on re-export. An intentionally absent peer leaves a caption. A missing full-scope partner or duplicate resolved object requires a finding with its locator.

## §3 Reader boundaries

| Condition | Proposed result |
| --- | --- |
| Intact matching package | Recover canonical chart and baseline. Preview matched fields against the observations. |
| Tagged objects copied from a known export with its manifest absent | Recover observations only where a caller supplies the matching export baseline and proves the requested scope. No standalone chart recovery. |
| Unsupported version, invalid package, missing baseline, mixed export instances, duplicate/ambiguous identity, or required peer absent | Return an explicit diagnostic. No inferred edit for the affected scope. Whole-chart recovery requires complete verified scope. |
| Stale or divergent source | Leave recovery available from the verified saved payload. Withhold apply to the current chart where the baseline and host identity cannot establish a match. |

Read without resolving external package relationships or executing chart content. Enforce size and entry-count limits before materializing parts and stop on duplicate part names. Proposed starting limits are 32 MiB input, 128 MiB expanded and 4,096 parts, based on the existing iState reader. The profile limits and diagnostic codes use **Standards Action**. Scripts in preserved SCJSON remain data during conversion.

## §4 Python package entry points

`scjson.pptx_package.Baseline` takes exact UTF-8 manifest bytes. The manifest contains `version`, `instance`, `scope`, `views`, `roots`, `charts`, `positions`, `objects` and `pairs`. Each chart record carries `id`, `encoding`, `digest` and `scjson`. Object records identify `chart`, `host`, `view`, `sheet`, `role` and their optional `pair`. An explicitly selected export can declare omitted objects. The instance and native tag locators use uppercase identifiers. Canonical SCJSON and host locators retain their original spelling.

The renderer can use `baseline.object_tags(key)` to place the native tags before calling `embed_baseline(pptx_bytes, baseline)`. The writer verifies that the native object inventory matches the declared scope, then appends the presentation-level custom XML carrier. Use `inspect_package` to recover chart bytes from an intact deck and obtain object bindings and pair destinations. For a copied fragment, pass both the original `baseline` and `selected_objects`. The result contains verified bindings and destinations for pairs that are present. Only an attached baseline can supply recovered chart bytes.

The reader validates identity and returns the observed slide and shape locators. Phase 02 supplies geometry and editable-field interpretation. The renderer writes actual PowerPoint links using the returned destinations. No SCXML/SCJSON converter entry point loads the PPTX codec.

## §8 Decisions

- **PCDN-SCJSON-PPTX-01-001** — Approved the presentation-level custom XML carrier, base64 payload, disclosure and initial reader limits. Native save/reopen and cross-deck paste remain qualification gates.
- **PCDN-SCJSON-PPTX-01-002** — Approved logical identity validation. If the presentation baseline is dropped during paste, a fragment requires the exact matching export baseline for scoped preview. A full chart claim requires the complete package.

## §12 Acceptance

- [x] `GATE-001` — Ratify the package grammar, scope, limits, disclosure and identity cases.
- [x] `GATE-002` — The native carrier specimen retained the complete baseline after reopen and each single-view extraction. Cross-deck shape, table and slide paste retained the tags and dropped the presentation baseline. The trial accepted a selected preview with the matching baseline and refused the missing, wrong and mixed baseline controls. [Native carrier trial](../../tests/pptx_corpus/phase01/README.md)
- [x] `GATE-003` — The native carrier specimen retained baseline bytes and both links after slide reorder. Rebuilding both links from the supplied baseline in the pasted deck restored navigation in the reopened slideshow. [Native carrier trial](../../tests/pptx_corpus/phase01/README.md)

## §15 Change log

### 0.1.0 — 2026-12-06 — drafted

**Author:** Codex\
**Change kind:** scope\
**Touches:** none\
**Summary:** Proposed the portable package and logical object identities.

#### Rationale

Scene objects can survive a paste while a source link or package part is dropped. Recovery and link rebuilding need independent evidence of the original package and logical objects.

### 0.2.0 — 2026-12-06 — ratified

**Author:** Ira Abbott (ratifier)\
**Change kind:** scope\
**Touches:** none\
**Summary:** Ratified the package contract and required the matching export baseline when PowerPoint drops it on cross-deck paste.

#### Rationale

The owner approved the three phase decisions and requested the native carrier trial first. The phase uses a packaged baseline for complete recovery and requires the matching source baseline for fragments whose copy operation drops that part.

### 0.3.0 — 2026-12-06 — amended

**Author:** Codex\
**Change kind:** clarification\
**Touches:** none\
**Summary:** Recorded the native carrier, fragment matching and link rebuild evidence.

### 0.4.0 — 2026-12-06 — amended

**Author:** Codex\
**Change kind:** clarification\
**Touches:** none\
**Summary:** Recorded the explicit Python carrier and object-matching API and its native replay.
