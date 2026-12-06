"""Check layout choices that do not require a desktop PowerPoint session.

Agent Name: scjson-pptx-layout-tests

Part of the scjson project.
Developed by Softoboros Technology Inc.
Licensed under the BSD 1-Clause License.
"""
from copy import deepcopy
from decimal import Decimal
from io import BytesIO
import json

import pytest

from scjson.pptx_layout import (
    LayoutField,
    TOLERANCE,
    _assert_tag_order,
    _changed,
    _coordinates,
    _write,
)


def test_native_threshold_is_inclusive_and_cell_comparison_is_exact():
    assert not _changed(TOLERANCE, Decimal(0), native=True)
    assert _changed(TOLERANCE + Decimal("0.000001"), Decimal(0), native=True)
    assert _changed(Decimal("0.000001"), Decimal(0), native=False)


def test_existing_position_aliases_and_vendor_keys_survive_an_edit():
    attrs = {"POSITION_X": "94.00", "posX": 94, "position": "94.0,100.00",
             "vendorID": "a", "vendorId": "b"}
    chart = {"state": [{"id": "Ready", "other_attributes": attrs}]}
    field = LayoutField("Chart", "state", ("Ready",), "x")
    _write(chart, field, Decimal("95.1250"))
    assert attrs == {"POSITION_X": "95.125", "posX": 95.125, "position": "95.125,100.00",
                     "vendorID": "a", "vendorId": "b"}
    attrs["position_x"] = "100"
    with pytest.raises(ValueError, match="Conflicting state"):
        _coordinates(attrs, "x")


def test_reordered_indistinguishable_transitions_withhold_tag_edits():
    chart = {"state": [{"id": "Ready", "transition": [
        {"event": "go", "target": ["Done"], "other_attributes": {"transition_drawing": "first"}},
        {"event": "go", "target": ["Done"], "other_attributes": {"transition_drawing": "second"}},
    ]}]}
    current = deepcopy(chart)
    field = LayoutField("Chart", "tag", (("Ready",), 0, 0, "Done", "outgoing"), "x")
    _assert_tag_order(chart, current, field)
    current["state"][0]["transition"].reverse()
    with pytest.raises(ValueError, match="Ambiguous transition order"):
        _assert_tag_order(chart, current, field)


def test_parallel_local_captions_are_separate_and_reopen_without_layout_edits():
    pptx = pytest.importorskip("pptx")
    from scjson.pptx_layout import review_layout
    from scjson.pptx_render import export_pptx

    events = ("request", "retry", "finish")
    chart = {"state": [{"id": "Active", "transition": [
        {"event": event, "cond": "available && permitted", "target": ["Done"]} for event in events
    ]}], "final": [{"id": "Done"}]}
    deck = export_pptx(json.dumps(chart).encode(), view="bubble")
    assert not deck.diagnostics
    shapes = pptx.Presentation(BytesIO(deck.data)).slides[0].shapes
    labels = [shape for shape in shapes if shape.name.startswith("LABEL-")]
    states = [shape for shape in shapes if shape.name in ("S0001", "S0002")]
    assert [s.text for s in labels] == [f"{event} [available && permitted]" for event in events]
    by_name = {s.name: s for s in shapes}
    for label in labels:
        if f"Leader for {label.name}" not in by_name:
            assert by_name[f"Key route for {label.name}"].text == by_name[f"Key caption for {label.name}"].text
    for i, label in enumerate(labels):
        for other in states + labels[:i]:
            assert (label.left + label.width <= other.left or other.left + other.width <= label.left or
                    label.top + label.height <= other.top or other.top + other.height <= label.top)
    review = review_layout(deck.data)
    assert not (review.changes or review.diagnostics or review.conflicts)


def test_authored_diameter_and_boundary_ports_survive_bubble_export():
    pptx = pytest.importorskip("pptx")
    from pptx.enum.shapes import MSO_SHAPE
    from scjson.pptx_render import export_pptx
    from scjson.pptx_layout import review_layout

    source = {"id":"Source", "other_attributes":{"BOX_SIZE":"auto","POSITION_X":"20","POSITION_Y":"30"},
              "transition":[{"event":"done","target":["Complete"]}]}
    target = {"id":"Complete","other_attributes":{"BOX_SIZE":"120","POSITION_X":"240","POSITION_Y":"9"}}
    deck = export_pptx(json.dumps({"state":[source],"final":[target]}).encode(),view="bubble")
    shapes = {s.name:s for s in pptx.Presentation(BytesIO(deck.data)).slides[0].shapes}
    left,right = shapes["S0001"],shapes["S0002"]
    line = shapes["ROUTE-B-001-S0001-0-0-LOCAL"]
    assert left.auto_shape_type == right.auto_shape_type == MSO_SHAPE.OVAL
    assert left.width.pt == left.height.pt == 78*.75
    assert right.width.pt == right.height.pt == 120*.75
    assert line.left == left.left+left.width and line.left+line.width == right.left
    assert line.top == left.top+left.height//2 == right.top+right.height//2
    assert not review_layout(deck.data).changes


def test_continuations_on_wide_sheets_approach_the_correct_side():
    pptx = pytest.importorskip("pptx")
    from scjson.pptx_render import export_pptx
    from scjson.pptx_layout import review_layout

    def positioned(name, x, **fields):
        return {"id":name,"other_attributes":{"BOX_SIZE":"auto","POSITION_X":str(x),"POSITION_Y":"30"},**fields}

    leaf = positioned("Leaf",1600,transition=[{"event":"finish","target":["Done"]}])
    chart = {"state":[positioned("Parent",100,state=[leaf])], "final":[positioned("Done",-100)]}
    deck = export_pptx(json.dumps(chart).encode(),view="bubble")
    shapes = {s.name:s for slide in pptx.Presentation(BytesIO(deck.data)).slides for s in slide.shapes}
    outgoing = next(s for name,s in shapes.items() if name.startswith("OUT-PAIR-"))
    incoming = next(s for name,s in shapes.items() if name.startswith("IN-PAIR-"))
    leaf_shape = next(s for s in shapes.values() if s.has_text_frame and s.text == "Leaf")
    done_shape = next(s for s in shapes.values() if s.has_text_frame and s.text == "Done")
    assert outgoing.left > leaf_shape.left+leaf_shape.width
    assert incoming.left+incoming.width < done_shape.left
    review = review_layout(deck.data)
    assert not (review.changes or review.conflicts or review.diagnostics)
