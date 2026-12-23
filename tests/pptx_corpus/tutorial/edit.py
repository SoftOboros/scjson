"""Check the new CLI with an authored mixed route and three native layout edits.

Agent Name: scjson-pptx-tutorial-edit-check

Part of the scjson project.
Developed by Softoboros Technology Inc.
Licensed under the BSD 1-Clause License.
"""
from argparse import ArgumentParser
from copy import deepcopy
import json
from pathlib import Path

from scjson.SCXMLDocumentHandler import SCXMLDocumentHandler
from scjson.pptx_package import inspect_package

from check import check_links, cli


def attrs(chart):
    return chart["state"][0]["state"][0]["transition"][0]["other_attributes"]


def fixture():
    chart = json.loads(SCXMLDocumentHandler().xml_to_json(
        '<scxml xmlns="http://www.w3.org/2005/07/scxml" version="1.0" initial="Working">'
        '<state id="Working" initial="Ready"><state id="Ready"><transition event="go" target="Done"/>'
        '<transition event="again"/></state></state><final id="Done"/></scxml>'))
    ready = chart["state"][0]["state"][0]
    ready["other_attributes"] = {"POSITION_X": "210.125", "position_y": "132"}
    ready["transition"][0]["other_attributes"] = {}
    chart["other_attributes"] = {"pptx_table_layout": json.dumps({"version": 1, "tables": {
        "T-001": {"origin": {"x": 12.5, "y": 33}}}}, separators=(",", ":"))}
    drawing = {"version": 1, "branches": [{"target": "Done",
        "outgoing": {"sheet": "Working", "label": {"x": 481, "y": 89},
            "tag": {"origin": {"x": 640, "y": 140}, "width": 130, "height": 35, "rotation": 0},
            "path": {"from": {"u": 1, "v": 0.5}, "to": "tag", "start": {"x": 388, "y": 164}, "segments": [
                {"kind": "line", "end": {"x": 453, "y": 164}},
                {"kind": "cubic", "first": {"x": 510, "y": 87}, "second": {"x": 590, "y": 218},
                 "end": {"x": 640, "y": 157.5}},
            ]}},
        "incoming": {"sheet": None, "tag": {"origin": {"x": 34, "y": 197}, "width": 110, "height": 35, "rotation": 0}}
    }]}
    attrs(chart).update(transition_drawing=json.dumps(drawing, separators=(",", ":")), vendorID="A", vendorId="B")
    return chart


def prepare(output):
    output.mkdir(parents=True, exist_ok=True)
    chart = fixture()
    source = output / "source.scjson"
    source.write_text(json.dumps(chart), encoding="utf-8")
    for view in ("tabular", "bubble", "both"):
        file = output / f"{view}.pptx"
        assert not cli("pptx", "export", source, "--view", view, "-o", file)
        imported = output / f"{view}.scjson"
        report = output / f"{view}-review.json"
        assert not cli("pptx", "import", file, "-o", imported, "--review", report)
        assert imported.read_bytes() == source.read_bytes()
        assert not json.loads(report.read_bytes())["changes"]


def verify(output):
    old = fixture()
    native, accepted, review = output / "edited.pptx", output / "accepted.scjson", output / "edited-review.json"
    cli("pptx", "import", native, "--accept-all", "-o", accepted, "--review", review)
    audit = json.loads(review.read_bytes())
    assert {(change["field"]["kind"], change["field"]["name"]) for change in audit["changes"]} == {
        ("route", "1.first.x"), ("tag", "x"), ("label", "y")}, audit
    assert len(audit["diagnostics"]) == 1 and "Chart-derived caption changed" in audit["diagnostics"][0], audit
    expected = json.loads(attrs(old)["transition_drawing"])
    outgoing = expected["branches"][0]["outgoing"]
    outgoing["tag"]["origin"]["x"] += 16
    outgoing["path"]["segments"][1]["first"]["x"] += 20
    outgoing["label"]["y"] += 8
    new = json.loads(accepted.read_bytes())
    actual = json.loads(attrs(new)["transition_drawing"])
    expected_half = outgoing
    actual_half = actual["branches"][0]["outgoing"]
    for expected_point, actual_point, axis in (
        (expected_half["tag"]["origin"], actual_half["tag"]["origin"], "x"),
        (expected_half["path"]["segments"][1]["first"], actual_half["path"]["segments"][1]["first"], "x"),
        (expected_half["label"], actual_half["label"], "y"),
    ):
        assert abs(expected_point[axis]-actual_point[axis]) < 0.01
        expected_point[axis] = actual_point[axis]
    assert expected == actual
    unchanged = deepcopy(new)
    attrs(unchanged)["transition_drawing"] = attrs(old)["transition_drawing"]
    assert unchanged == old
    assert not cli("pptx", "export", accepted, "--view", "tabular", "-o", output / "accepted-table.pptx")
    assert not cli("pptx", "import", output / "accepted-table.pptx", "-o", output / "table-recovered.scjson")
    assert not cli("pptx", "export", output / "table-recovered.scjson", "--view", "bubble",
                   "-o", output / "accepted-bubble.pptx")
    assert not cli("pptx", "import", output / "accepted-bubble.pptx", "--review", output / "repeat.json")
    repeat = json.loads((output / "repeat.json").read_bytes())
    assert not repeat["changes"] and not repeat["diagnostics"], repeat
    file = output / "accepted-bubble.pptx"
    package = inspect_package(file.read_bytes())
    assert len(package.destinations) == 2
    check_links(file, package.baseline.manifest())
    print(json.dumps(audit, indent=2))


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--verify", action="store_true")
    options = parser.parse_args()
    (verify if options.verify else prepare)(options.output.resolve())
