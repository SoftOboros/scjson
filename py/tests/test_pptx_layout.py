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
