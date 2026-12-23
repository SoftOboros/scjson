# PPTX layout v1 registration

This optional CONV-G profile supplies the editable field mapping for [SCJSON-PPTX-02](../../concepts/SCJSON-PPTX-02-CONCEPTS.md). It uses existing extension attributes and the unchanged SCXML converter. Authored data and its layout belong to the SCJSON document. PowerPoint object IDs and the export baseline belong to the package.

| Owner and key | Value and mapping |
| --- | --- |
| State-like element, `position_x` and `position_y` | A finite decimal in shared sheet-local pixels. Read `POSITION_X/Y`, `positionX/Y`, `pos_x/y` and `posX/Y` as legacy scalars. The original `position` string or object remains readable. Where aliases coexist, compare their numeric meanings before applying an edit. Update the existing spelling if unambiguous. New scalar values are canonical decimal text. |
| SCXML root, `pptx_table_layout` | Compact JSON in a string extension. The object has `version: 1` and `tables`, keyed by table identity. Each table may carry its sheet-local `origin`, `column_widths`, `row_heights` keyed by row ID, and `row_order`. Widths and heights are positive numbers in sheet-local pixels. Order is an array of unique row IDs. Editing it does not reorder the chart's transitions. |
| Transition, `transition_drawing` | Preserve the registered iState transition-owned drawing shape. An XML-compatible SCJSON document carries compact JSON as a string. Keep an existing typed JSON value typed when accepting an edit from a JSON-only baseline. The first slice edits the `tag.origin.x/y` of an existing `outgoing` or `incoming` branch at that branch's authored target ID and ordinal. Keep its route, controls, attachments and other properties exactly as supplied. |

A typed JSON extension supported by a host can remain typed in SCJSON and in a PPTX baseline. The XML-safe lexical forms in this profile survive the existing XML writer and reader. This profile leaves the core schema and default converter handling unchanged.

## Phase 02 observation mapping

An export can declare `positions.observations` as an object keyed by verified object ID. Each descriptor declares a `kind` and `values` as observed at export. `frame` carries its dimensions. `state` and `tag` carry the observed origin and can carry the original rotation in degrees and size in sheet pixels. `table` carries the table location and dimensions, the physical row IDs, and the state coordinate cells' host paths and observed values. Each editable shape or table is paired with a frame on the same logical sheet. The editable row keeps its ID in its first cell. Native table dimensions are read in sheet coordinates. Direct coordinate cells are decimal text and carry an axis and an explicit column index in the observation descriptor. An invalid row or column mapping withholds that table's observations.

An intact package can supply its own chart snapshot. A copied fragment supplies positional observations for explicit scope. Apply from that fragment requires the exact export baseline and current chart from the caller.

The Phase 02 slice covers state coordinates, table geometry and order, and existing transition tag origins. Native path-point and label editing and frame recovery without an intact frame require their own qualification.

The general writer uses the same observation mapping. A `route` observation records the sheet-local start and ordered line or cubic points for a `local`, `outgoing`, or `incoming` drawing. A `label` observation records the origin of an outgoing transition label. Both use the existing transition and target branch locator. An accepted edit to derived geometry creates the matching field in `transition_drawing`. The export supplies the unedited points needed to instantiate a path. The importer preserves attachment intent and withholds route edits when PowerPoint changes the segment sequence. Shape captions and chart-derived table cells carry a read-only comparison value.
