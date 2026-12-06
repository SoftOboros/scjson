"""Run the Phase 02 positional round trips with desktop PowerPoint.

Agent Name: scjson-pptx-layout-trial

Part of the scjson project.
Developed by Softoboros Technology Inc.
Licensed under the BSD 1-Clause License.
"""
from argparse import ArgumentParser
from base64 import b64encode
from copy import deepcopy
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import subprocess
from uuid import uuid4

from lxml import etree
from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE
from pptx.opc.constants import CONTENT_TYPE, RELATIONSHIP_TYPE
from pptx.opc.packuri import PackURI
from pptx.opc.package import Part
from pptx.oxml.xmlchemy import OxmlElement
from pptx.util import Emu, Pt

from scjson.SCXMLDocumentHandler import SCXMLDocumentHandler
from scjson.pptx_layout import DRAW, _behavior, _coordinates, review_layout
from scjson.pptx_package import Baseline, P, embed_baseline, inspect_package


CHART = "Nested"
OFFSET = (100, 90)
FRAME = (800, 440)
TABLE = {"origin": {"x": 65, "y": 40}, "row_order": ["ROW1", "ROW2", "ROW3"],
         "column_widths": [85, 95, 95, 445], "row_heights": {"ROW1": 75, "ROW2": 75, "ROW3": 75}}
PATH = [{"kind": "line", "end": {"x": 275, "y": 120}},
        {"kind": "cubic", "first": {"x": 300, "y": 65},
         "second": {"x": 345, "y": 165}, "end": {"x": 360, "y": 120}}]
DRAWING = {"version": 1, "branches": [{"target": "Done",
    "outgoing": {"sheet": "Working", "path": {"start": {"x": 210, "y": 120}, "segments": PATH,
                                              "from": "free", "to": "free"},
                 "tag": {"origin": {"x": 360, "y": 102.5}, "width": 85, "height": 35, "rotation": 0}},
    "incoming": {"sheet": None,
                 "tag": {"origin": {"x": 105, "y": 250}, "width": 85, "height": 35, "rotation": 180}}}]}


def compact(value):
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False)


def source():
    chart = json.loads(SCXMLDocumentHandler().xml_to_json(
        '<scxml xmlns="http://www.w3.org/2005/07/scxml" version="1.0" initial="Working">'
        '<state id="Working" initial="Ready"><state id="Ready">'
        '<transition event="go" target="Done"/><transition event="again"/></state></state>'
        '<final id="Done"/></scxml>'))
    ready = chart["state"][0]["state"][0]
    ready["other_attributes"] = {"POSITION_X": "110.125", "position_y": "100"}
    ready["transition"][0]["other_attributes"] = {"transition_drawing": compact(DRAWING),
                                                 "vendorID": "upper", "vendorId": "lower"}
    chart["final"][0]["other_attributes"] = {"position": "410,250"}
    chart["other_attributes"] = {"pptx_table_layout": compact({"version": 1, "tables": {"main": TABLE}})}
    return chart


def px(value):
    return Emu(round(float(value) * 9525))


def native_tags(presentation, slide, shape, tags, key):
    element = OxmlElement("p:tagLst")
    for name, value in tags.items():
        entry = OxmlElement("p:tag")
        entry.set("name", name)
        entry.set("val", value)
        element.append(entry)
    part = Part(PackURI(f"/ppt/tags/{key}.xml"), CONTENT_TYPE.PML_TAGS, presentation.part.package,
                etree.tostring(element))
    rel_id = slide.part.relate_to(part, RELATIONSHIP_TYPE.TAGS)
    data = OxmlElement("p:custDataLst")
    tag = OxmlElement("p:tags")
    tag.set("{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id", rel_id)
    data.append(tag)
    shape._element.find(f".//{P}nvPr").append(data)


def draw_route(slide, route):
    vertices = [route["start"]]
    for segment in route["segments"]:
        vertices.extend(segment[key] for key in ("first", "second", "end") if key in segment)
    x, y = (min(point[axis] for point in vertices) for axis in "xy")
    w, h = (max(point[axis] for point in vertices) - start for axis, start in (("x", x), ("y", y)))
    shape = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, px(x+OFFSET[0]), px(y+OFFSET[1]), px(w), px(h))
    shape.name = "ROUTE"
    shape.fill.background()
    shape.line.width = Pt(2)
    properties = shape._element.spPr
    preset = properties.find(DRAW+"prstGeom")
    custom = OxmlElement("a:custGeom")
    listing = OxmlElement("a:pathLst")
    native = OxmlElement("a:path")
    native.set("w", str(px(w)))
    native.set("h", str(px(h)))
    native.set("fill", "none")
    listing.append(native)
    custom.append(listing)
    properties.replace(preset, custom)
    commands = [("moveTo", [route["start"]])]
    for segment in route["segments"]:
        if segment["kind"] == "line":
            commands.append(("lnTo", [segment["end"]]))
        else:
            commands.append(("cubicBezTo", [segment[key] for key in ("first", "second", "end")]))
    for command, points in commands:
        node = OxmlElement(f"a:{command}")
        for point in points:
            vertex = OxmlElement("a:pt")
            vertex.set("x", str(px(point["x"]-x)))
            vertex.set("y", str(px(point["y"]-y)))
            node.append(vertex)
        native.append(node)


def route_points(shape):
    """Read the untransformed freeform points independently of the layout reader."""
    path, = shape._element.findall(f".//{DRAW}path")
    assert [etree.QName(command).localname for command in path] == ["moveTo", "lnTo", "cubicBezTo"]
    left, top = shape.left / 9525 - OFFSET[0], shape.top / 9525 - OFFSET[1]
    return [{"x": left + int(point.get("x"))/9525, "y": top + int(point.get("y"))/9525}
            for point in path.iter(DRAW+"pt")]


def export(chart, file, views=("TABULAR", "BUBBLE")):
    presentation = Presentation()
    presentation.slide_width, presentation.slide_height = px(1280), px(720)
    objects, observations, shapes, pairs = {}, {}, {}, {}
    ready = chart["state"][0]["state"][0]
    done = chart["final"][0]
    attrs = ready["other_attributes"]
    state_hosts = {"READY": ["Working", "Ready"], "DONE": ["Done"]}
    positions = {name: {axis: float(_coordinates(node["other_attributes"], axis)[0]) for axis in "xy"}
                 for name, node in (("READY", ready), ("DONE", done))}

    def track(slide, key, role, view, host, shape, observation):
        shape.name = key
        objects[key] = {"role": role, "view": view, "sheet": slide.name, "chart": CHART, "host": host}
        observations[key] = observation
        shapes[key] = slide, shape

    def sheet(name, view):
        slide = presentation.slides.add_slide(presentation.slide_layouts[6])
        slide.name = name
        frame = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, *map(px, (*OFFSET, *FRAME)))
        frame.fill.background()
        frame.line.fill.background()
        track(slide, f"FRAME-{name}", "FRAME", view, {"frame": name}, frame,
              {"kind": "frame", "dimensions": list(FRAME)})
        return slide

    def bubble(slide, key, role, host, kind, origin, dimensions, shape=MSO_SHAPE.OVAL, rotation=0):
        x, y = origin["x"] + OFFSET[0], origin["y"] + OFFSET[1]
        element = slide.shapes.add_shape(shape, *map(px, (x, y, *dimensions)))
        element.text = key
        element.rotation = rotation
        track(slide, key, role, "BUBBLE", host, element,
              {"kind": kind, "values": {"origin": origin, "rotation": rotation, "size": list(dimensions)}})
        return element

    if "TABULAR" in views:
        slide = sheet("TABLE", "TABULAR")
        table = json.loads(chart["other_attributes"]["pptx_table_layout"])["tables"]["main"]
        origin = table["origin"]
        rows, widths = table["row_order"], table["column_widths"]
        heights = table["row_heights"]
        grid = slide.shapes.add_table(len(rows), len(widths),
            px(origin["x"]+OFFSET[0]), px(origin["y"]+OFFSET[1]), px(sum(widths)), px(sum(heights.values())))
        for col, width in zip(grid.table.columns, widths):
            col.width = px(width)
        cells = []
        for i, row in enumerate(rows):
            name = {"ROW1": "READY", "ROW2": "DONE"}.get(row)
            grid.table.rows[i].height = px(heights[row])
            grid.table.cell(i, 0).text = row
            grid.table.cell(i, 3).text = {
                "ROW1": "Working / Ready · 1 · go → Done",
                "ROW2": "Done · final",
                "ROW3": "Working / Ready · 2 · again → stays in Ready",
            }[row]
            if name is None:
                continue
            for column, axis in enumerate("xy", 1):
                value = str(_coordinates(attrs, axis)[0]) if name == "READY" else str(positions[name][axis])
                grid.table.cell(i, column).text = value
                cells.append({"row": row, "column": column, "axis": axis, "state": state_hosts[name],
                              "baseline": value})
        track(slide, "GRID", "TABLE", "TABULAR", {"table": "main"}, grid,
              {"kind": "table", "values": table, "coordinate_cells": cells})

    if "BUBBLE" in views:
        a, b = sheet("A", "BUBBLE"), sheet("B", "BUBBLE")
        branch = json.loads(ready["transition"][0]["other_attributes"]["transition_drawing"])["branches"][0]
        draw_route(a, branch["outgoing"]["path"])
        for slide, state in ((a, "READY"), (b, "DONE")):
            bubble(slide, state, "STATE", {"state": state_hosts[state]}, "state", positions[state], (100, 40))
        for slide, partner, key, role, direction in ((a, b, "OUT", "OUTPUT", "outgoing"),
                                                      (b, a, "IN", "INPUT", "incoming")):
            host = {"source": state_hosts["READY"], "transition": 0, "target": 0,
                    "target_id": "Done", "direction": direction}
            tag = branch[direction]["tag"]
            element = bubble(slide, key, role, host, "tag", tag["origin"], (tag["width"], tag["height"]),
                             MSO_SHAPE.PENTAGON, tag["rotation"])
            element.click_action.target_slide = partner
            objects[key]["pair"] = "READY-DONE"
        pairs["READY-DONE"] = ["OUT", "IN"]

    payload = compact(chart).encode()
    baseline = Baseline(compact({"version": 1, "instance": str(uuid4()).upper(), "scope": "complete",
        "views": list(views), "roots": [CHART],
        "charts": [{"id": CHART, "encoding": "base64", "scjson": b64encode(payload).decode(),
                    "digest": sha256(payload).hexdigest().upper()}],
        "objects": objects, "pairs": pairs, "positions": {"observations": observations}}).encode())
    for key, (slide, shape) in shapes.items():
        native_tags(presentation, slide, shape, baseline.object_tags(key), key)
    raw = BytesIO()
    presentation.save(raw)
    file.write_bytes(embed_baseline(raw.getvalue(), baseline))


def verify(out):
    original = source()
    converter = SCXMLDocumentHandler()
    script = Path(__file__).with_name("native.ps1")

    def native(stem, case):
        result = out / f"{case}.pptx"
        version = subprocess.check_output(["pwsh", "-NoProfile", "-File", str(script),
            str(out / f"{stem}.pptx"), str(result), case], text=True).strip()
        return result, version

    def open_review(file, current=None):
        return review_layout(file.read_bytes(), current={CHART: current} if current is not None else None)

    def applied(review):
        return review.apply(change.field for change in review.changes)[CHART]

    def fields(review):
        return sorted((change.field.kind, change.field.name) for change in review.changes)

    def assert_reexport(chart, views, name):
        file = out / f"{name}.pptx"
        export(chart, file, views)
        second = open_review(file)
        assert not second.changes and not second.diagnostics, (name, second)
        assert applied(second) == chart
        if "BUBBLE" in views:
            with_links = inspect_package(file.read_bytes())
            assert set(with_links.destinations) == {"OUT", "IN"}
            deck = Presentation(file)
            slides = {slide.name: slide for slide in deck.slides}
            route, = [shape for shape in slides["A"].shapes if shape.name == "ROUTE"]
            assert route_points(route) == [
                {"x": 210, "y": 120}, {"x": 275, "y": 120}, {"x": 300, "y": 65},
                {"x": 345, "y": 165}, {"x": 360, "y": 120}]
            for starting, tag, ending in (("A", "OUT", "B"), ("B", "IN", "A")):
                shape, = [shape for shape in slides[starting].shapes if shape.name == tag]
                assert shape.click_action.target_slide.slide_id == slides[ending].slide_id

    export(original, out / "original.pptx")
    blank = open_review(out / "original.pptx")
    assert not blank.changes and not blank.diagnostics, blank
    table_file, version = native("original", "table")
    table_review = open_review(table_file)
    assert not table_review.diagnostics and fields(table_review) == [
        ("state", "x"), ("table", "column_widths"), ("table", "origin"),
        ("table", "row_heights"), ("table", "row_order")], table_review
    table_chart = applied(table_review)
    assert table_chart["state"][0]["state"][0]["other_attributes"]["POSITION_X"] == "160.125"
    saved_table = json.loads(table_chart["other_attributes"]["pptx_table_layout"])["tables"]["main"]
    assert saved_table == {"origin": {"x": 81, "y": 40}, "row_order": ["ROW2", "ROW1", "ROW3"],
                           "column_widths": [85, 111, 95, 445],
                           "row_heights": {"ROW2": 83, "ROW1": 75, "ROW3": 75}}, saved_table
    assert_reexport(table_chart, ("BUBBLE",), "table-to-bubble")
    carried = applied(open_review(out / "table-to-bubble.pptx"))
    assert_reexport(carried, ("TABULAR",), "table-to-bubble-to-table")

    bubble_file, _ = native("original", "bubble")
    bubble_review = open_review(bubble_file)
    assert not bubble_review.diagnostics and fields(bubble_review) == [("state", "y"), ("tag", "x")], bubble_review
    bubble_chart = applied(bubble_review)
    ready = bubble_chart["state"][0]["state"][0]
    assert ready["other_attributes"]["position_y"] == "112"
    branch = json.loads(ready["transition"][0]["other_attributes"]["transition_drawing"])["branches"][0]
    expected = deepcopy(DRAWING["branches"][0])
    expected["outgoing"]["tag"]["origin"]["x"] = 380
    assert branch == expected, branch
    assert_reexport(bubble_chart, ("TABULAR",), "bubble-to-table")
    carried = applied(open_review(out / "bubble-to-table.pptx"))
    assert_reexport(carried, ("BUBBLE",), "bubble-to-table-to-bubble")
    repeat_file, _ = native("bubble-to-table-to-bubble", "resave")
    repeat = open_review(repeat_file)
    assert not repeat.changes and not repeat.diagnostics and applied(repeat) == bubble_chart, repeat

    conflict_file, _ = native("original", "conflict")
    conflict = open_review(conflict_file)
    assert len(conflict.diagnostics) == 1 and "conflicting edits between views" in conflict.diagnostics[0], conflict
    assert sorted(round(float(value), 3) for value in conflict.conflicts[0].deck_values) == [150.125, 160.125]
    assert set(fields(conflict)) == {("table", name) for name in
                                    ("column_widths", "origin", "row_heights", "row_order")}, conflict
    assert conflict.apply([])[CHART] == original
    only_order = next(change.field for change in conflict.changes if change.field.name == "row_order")
    partial = conflict.apply([only_order])[CHART]
    assert json.loads(partial["other_attributes"]["pptx_table_layout"])["tables"]["main"] == (
        TABLE | {"row_order": ["ROW2", "ROW1", "ROW3"]})
    assert partial["state"] == original["state"]

    moved_current = deepcopy(original)
    moved_current["state"][0]["state"][0]["other_attributes"]["position_y"] = "150"
    concurrent = open_review(bubble_file, moved_current)
    assert fields(concurrent) == [("tag", "x")] and len(concurrent.diagnostics) == 1, concurrent
    assert applied(concurrent)["state"][0]["state"][0]["other_attributes"]["position_y"] == "150"
    stale = deepcopy(original)
    stale["state"][0]["state"][0]["transition"][0]["event"] = "other"
    blocked = open_review(bubble_file, stale)
    assert not blocked.changes and "Stale chart behavior" in blocked.diagnostics[0], blocked

    transformed, _ = native("original", "transform")
    transform = open_review(transformed)
    assert not transform.changes and not transform.diagnostics and applied(transform) == original, transform
    limits_file, _ = native("original", "tolerance")
    limits = open_review(limits_file)
    assert not limits.diagnostics and fields(limits) == [("state", "x"), ("state", "y")], limits
    by_axis = {change.field.name: change for change in limits.changes}
    assert by_axis["x"].field.owner == ("Done",) and str(by_axis["x"].after) == "410.0001", limits
    assert by_axis["y"].field.owner == ("Working", "Ready") and 100.014 < by_axis["y"].after < 100.016, limits
    match_file, _ = native("original", "matching")
    matching = open_review(match_file)
    assert not matching.diagnostics and fields(matching) == [("state", "x")], matching
    assert str(matching.changes[0].after) == "160.125"

    for chart in (table_chart, bubble_chart, partial):
        assert _behavior(chart) == _behavior(original)
        cycle = compact(chart)
        for _ in range(2):
            cycle = converter.xml_to_json(converter.json_to_xml(cycle))
            assert json.loads(cycle) == chart

    results = {"powerpoint": version, "table_changes": fields(table_review), "bubble_changes": fields(bubble_review),
               "view_conflicts": len(conflict.diagnostics), "host_conflicts": len(concurrent.diagnostics),
               "transform_changes": len(transform.changes), "repeat_changes": len(repeat.changes),
               "stale_changes": len(blocked.changes), "matching_view_changes": len(matching.changes),
               "tolerance_changes": fields(limits), "xml_cycles_per_result": 2, "tag_links": 2}
    results["sha256"] = {file.name: sha256(file.read_bytes()).hexdigest() for file in sorted(out.glob("*.pptx"))}
    (out / "results.json").write_text(json.dumps(results, indent=2), encoding="utf-8")
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    args = ArgumentParser(description=__doc__)
    args.add_argument("output", type=Path)
    output = args.parse_args().output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    verify(output)
