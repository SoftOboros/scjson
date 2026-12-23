# SCJSON-PPTX-02 Views and layout edits

**Document ID:** SCJSON-PPTX-02\
**Revision:** 0.3.0\
**Status:** Registered and exercised the intact-frame position profile on December 6, 2026. Native path-point and label edits remain open.

## §0 Authority

[SCJSON-PPTX-00](SCJSON-PPTX-00-CONCEPTS.md) governs the two views and position preservation. [Phase 01](SCJSON-PPTX-01-CONCEPTS.md) owns the portable package, identity and scope. This phase defines the mapping from editable PowerPoint objects to shared chart geometry and view-specific layout. [CONV-G](SCJSON-CONV-00-CONCEPTS.md#conv-g-extension-metadata-registry-and-optional-schemas) owns registration of optional SCJSON metadata.

## §1 Coordinates and storage

Use unzoomed sheet-local pixels with a top-left origin, x increasing right and y increasing down. 1 px equals 9,525 EMU or 0.75 pt at unit scale. Remove enclosing group and frame transforms before comparing geometry. An unchanged value retains its original precision and explicit or inherited status. A missing or singular frame or an unresolved mapping withholds observations for the affected sheet. Controller's frameless recovery is separate evidence for a later profile decision.

The native geometry tolerance is inclusive at 0.01 pt per sheet-local coordinate. For a directly edited numeric table cell, parse a finite decimal in the declared unit and compare the authored value independently of native geometry tolerance. The coefficient, unit, comparison rule and field meaning use **Standards Action**.

Ingested SCJSON carries both views' authored positions even when a package renders only one. Re-export from that SCJSON without access to the original deck. Persist only the fields a caller accepts. Preserve missing values, even if the writer fills them in to produce readable output. The [CONV-G profile](../schemas/other_attributes/pptx-layout-v1.md) registers the shared keys and the versioned table layout encoding. Its XML-safe forms passed two cycles of the existing converter.

## §2 First editable field matrix

| Field group | Tabular observation | Bubble observation | Owner |
| --- | --- | --- | --- |
| State position | Explicit editable X and Y cells with their declared sheet and unit. | State shape origin relative to its sheet frame. | Shared authored state position |
| Table position | Table origin, column widths, row heights and presentation row order. Row identity follows its row. | Carry the values from the baseline. | Tabular view |
| Transition label placement | Table row and label placement under the tabular mapping. | Bubble route label origin relative to its sheet frame. | The view in which the label is drawn |
| Bubble path and tag geometry | Preserve the saved values. | Editable line and cubic points and tag boxes. Keep endpoints, ordered controls and attachment intent separate. | Transition branch, on the relevant sheet |
| Final text, guards, actions, source and destination | Read only as chart-derived display. | Read only as chart-derived display. | Canonical chart |

An edit to a coordinate cell changes the same position field as a moved bubble. A visual row move changes the tabular layout only. A table caption edit or bubble rename cannot alter executable chart content. Repeated, unidentified or missing rows are review cases. Unsupported geometry remains in the baseline and produces a diagnostic when the reader detects a proposed change outside the editable matrix.

## §3 View behavior

- **Tabular:** Native editable rows keep source, branch number, event or automatic status, guard and destination visible or available in their full recorded form. Show a targetless row as staying in the source state. Keep its original ordinal even when it lacks a destination.
- **Bubble:** Native state shapes, labels and routes reflect saved positions and explicit paths. A targetless transition uses an annotation at its source without a destination arrow. An actual self-loop has the state as its target. Preserve authored paths that are outside the editable profile.
- **Both:** Split dense material without changing relative branch order. Identify both halves of each cross-sheet transition. Preserve invocation relationships independently of transition rows and arrows. Pairs from one view retain that view's sheet destinations.

## §4 Apply and conflict rules

For each supported leaf, compare the deck observation, the export baseline and the current saved value the host supplies. An unchanged deck leaves the current authored value in place. If the chart kept the baseline and the deck edits it, return an eligible change. Identical edits from multiple views converge. If the chart or two views supply different edits to the same leaf, return the alternatives under one diagnostic. Separate tabular and bubble positions can both be accepted. Keep unaccepted fields out of the returned patch. Re-import after an accepted edit must be a no-op.

## §8 Decisions

- **PCDN-SCJSON-PPTX-02-001** — Approved shared state coordinates and separate authored table and bubble layouts. GATE-001 requires the CONV-G field registration, including exact keys, extension representation and legacy aliases, before implementing field writes.
- **PCDN-SCJSON-PPTX-02-002** — Approved the intact-frame first profile, inclusive tolerance and unsupported geometry diagnostics. Qualify same-sheet loops, multi-target branches and nonzero legacy curve editing separately from preservation of their canonical data.

## §12 Acceptance

- [x] `GATE-001` — Record the ratified field matrix and tolerance. Complete the CONV-G metadata registration before field writes.
- [x] `GATE-002` — Move a table row, edit a coordinate cell, ingest and switch representations. Recover the same shared state position and restore the edited table layout when the table is rendered again.
- [x] `GATE-003` — Move a bubble and reshape a line/cubic path or move a paired tag, ingest and switch through the tabular view. Recover the same state position, path and tag geometry when bubbles are rendered again.
- [x] `GATE-004` — Preserve source branch order and require review for conflicting shared coordinate edits. Apply other accepted layout fields independently. A transform-only or repeated import yields no changes.

The [PowerPoint corpus receipt](../../tests/pptx_corpus/phase02/README.md) records the nested fixture and desktop checks. GATE-003 used a tag move and compared the preserved line and cubic points on re-export. The remaining editable fields need separate native evidence for path points, label placement, and supported route topologies. A general chart renderer and iState adoption remain open.

## §15 Change log

### 0.1.0 — 2026-12-06 — drafted

**Author:** Codex\
**Change kind:** scope\
**Touches:** none\
**Summary:** Proposed positional mapping and conflict handling for tabular and bubble views.

#### Rationale

Physical row order is a useful editable layout property and executable branch order is chart data. Separating the two lets either view carry and edit positions while preserving transition priority.

### 0.2.0 — 2026-12-06 — ratified

**Author:** Ira Abbott (ratifier)\
**Change kind:** scope\
**Touches:** none\
**Summary:** Ratified the shared positions, view-specific layouts and first-profile comparison rules.

#### Rationale

The owner ratified the combined phase walkthrough. Either view can carry the full layout. Field registration and native edit evidence remain execution gates.

### 0.3.0 — 2026-12-06 — qualification evidence

**Author:** Codex\
**Change kind:** verification\
**Touches:** CONV-G optional layout metadata and Python PPTX review\
**Summary:** Registered shared state positions, table layout and transition tag origins. Verified both view-switch cycles against PowerPoint-edited fixtures, with transform, conflict and repeated-import controls.

#### Rationale

An editable table and bubble drawing can share state positions while carrying each other's authored layout. The fixture demonstrated that relationship using native PowerPoint edits, with the existing SCXML converter as a separate round-trip control.
