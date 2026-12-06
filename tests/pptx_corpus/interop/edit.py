"""Exercise editable state coordinates in both directions of the PPTX exchange.

Agent Name: scjson-pptx-interop-edits-test

Part of the scjson project.
Developed by Softoboros Technology Inc.
Licensed under the BSD 1-Clause License.
"""
from argparse import ArgumentParser
from copy import deepcopy
from io import BytesIO
import json
from pathlib import Path
import subprocess
import sys
from zipfile import ZIP_DEFLATED, ZipFile

from lxml import etree

from check import HERE, VIEWS, _check_import, _command, _digest, _reference_identity, _run, _same_json
from scjson import pptx_package


A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
P = "{http://schemas.openxmlformats.org/presentationml/2006/main}"
STATE = ["Working", "Ready"]
SOURCE_X = 210.125
MOVED_X = 246.125
DIVERGENT_X = 228.125


def _element(root, binding):
    node, = (entry for entry in root.iter(P+"cNvPr") if entry.get("id") == binding.shape_id)
    return node.getparent().getparent()


def _table_cell(table, row_id, column):
    def cells(row):
        return row.findall(A+"tc")

    def text(cell):
        return "".join(e.text or "" for e in cell.iter(A+"t"))

    row, = (row for row in table.iter(A+"tr") if text(cells(row)[0]) == row_id)
    return cells(row)[column]


def _table_edit(roots, manifest, bindings, value):
    matches = [(key, cell) for key, observed in manifest["positions"]["observations"].items()
               for cell in observed.get("coordinate_cells", [])
               if cell["state"] == STATE and cell["axis"] == "x"]
    (key, cell), = matches
    binding = bindings[key]
    table = _element(roots[binding.slide_part], binding)
    text_nodes = list(_table_cell(table, cell["row"], cell["column"]).iter(A+"t"))
    text_nodes[0].text = str(value)
    for element in text_nodes[1:]:
        element.text = ""


def _bubble_edit(roots, manifest, bindings, value):
    objects = manifest["objects"]
    observations = manifest["positions"]["observations"]
    key, = (key for key, obj in objects.items() if obj["view"] == "BUBBLE" and
            obj["role"] == "STATE" and obj["host"]["state"] == STATE)
    obj = objects[key]
    frame_key, = (key for key, observed in observations.items() if observed["kind"] == "frame" and
                  objects[key]["view"] == "BUBBLE" and objects[key]["sheet"] == obj["sheet"])
    binding, frame = bindings[key], bindings[frame_key]
    if frame.slide_part != binding.slide_part:
        raise ValueError("The state and its tagged frame are on different slides.")
    slide = roots[binding.slide_part]
    physical_width = int(_element(slide, frame).find(f"{P}spPr/{A}xfrm/{A}ext").get("cx"))
    observed_width = observations[frame_key]["dimensions"][0]
    state_origin = _element(slide, binding).find(f"{P}spPr/{A}xfrm/{A}off")
    state_x = observations[key]["values"]["origin"]["x"]
    state_origin.set("x", str(round(int(state_origin.get("x")) + (value - state_x) * physical_width / observed_width)))


def _edited(data, table_x, bubble_x):
    inspection = pptx_package.inspect_package(data)
    manifest = inspection.baseline.manifest()
    bindings = {binding.key: binding for binding in inspection.bindings}
    with ZipFile(BytesIO(data)) as source:
        roots = {path: etree.fromstring(source.read(path)) for path in {b.slide_part for b in bindings.values()}}
        if table_x is not None:
            _table_edit(roots, manifest, bindings, table_x)
        if bubble_x is not None:
            _bubble_edit(roots, manifest, bindings, bubble_x)
        result = BytesIO()
        with ZipFile(result, "w", ZIP_DEFLATED) as edited:
            for path in source.namelist():
                content = etree.tostring(roots[path], encoding="UTF-8", xml_declaration=True) if path in roots else source.read(path)
                edited.writestr(path, content)
    return result.getvalue()


def _matching_field(item):
    field = item["field"]
    return field["kind"] == "state" and field["name"] == "x" and field["owner"] == STATE


def _check_edit(chart, review, expected, conflict):
    result = json.loads(chart.read_bytes())
    authored = result["state"][0]["state"][0]["other_attributes"]["POSITION_X"]
    if not isinstance(authored, str) or abs(float(authored) - (SOURCE_X if conflict else MOVED_X)) > 0.01334:
        raise ValueError(f"Unexpected accepted X value or lexical representation: {authored!r}")
    result["state"][0]["state"][0]["other_attributes"]["POSITION_X"] = str(SOURCE_X)
    if not _same_json(result, expected):
        raise ValueError("Other chart data changed when applying the coordinate edit.")
    record = json.loads(review.read_bytes())
    if conflict:
        if record["changes"] or len(record["conflicts"]) != 1 or not _matching_field(record["conflicts"][0]):
            raise ValueError(f"Expected one withheld state-coordinate conflict: {record}")
    elif record["conflicts"] or record["diagnostics"] or len(record["changes"]) != 1 or not _matching_field(record["changes"][0]):
        raise ValueError(f"Expected one clean state-coordinate change: {record}")
    return {"authored_x": authored, "changes": len(record["changes"]), "conflicts": len(record["conflicts"])}


def run(output, candidate):
    """Cross both writers and readers using one controlled edit per specimen."""
    fixture = HERE / "nested.scjson"
    expected = json.loads(fixture.read_bytes())
    reference = [sys.executable, "-B", "-m", "scjson"]
    lanes = {"python": reference, "candidate": candidate}
    output.mkdir(parents=True, exist_ok=False)
    records = []
    failures = 0
    cases = {
        "table": ("tabular", MOVED_X, None),
        "bubble": ("bubble", None, MOVED_X),
        "agree": ("both", MOVED_X, MOVED_X),
        "conflict": ("both", MOVED_X, DIVERGENT_X),
    }
    for writer, command in lanes.items():
        decks = {}
        for view in VIEWS:
            deck = output / f"{writer}-{view}.pptx"
            try:
                _run(command, ("pptx", "export", fixture, "--view", view, "-o", deck), reference=writer == "python")
                decks[view] = deck.read_bytes()
            except (OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
                failures += 1
                records.append({"writer": writer, "view": view, "error": str(exc)})
        for case, (view, table_x, bubble_x) in cases.items():
            if view not in decks:
                continue
            specimen = output / f"{writer}-{case}-edited.pptx"
            try:
                specimen.write_bytes(_edited(decks[view], table_x, bubble_x))
            except (ValueError, TypeError, KeyError, AttributeError, IndexError) as exc:
                failures += 1
                records.append({"writer": writer, "case": case, "error": str(exc)})
                continue
            for reader, read_command in lanes.items():
                stem = f"{writer}-{case}-to-{reader}"
                chart, review = output / f"{stem}.scjson", output / f"{stem}.json"
                record = {"writer": writer, "reader": reader, "case": case, "edited_sha256": _digest(specimen.read_bytes())}
                records.append(record)
                try:
                    _run(read_command, ("pptx", "import", specimen, "-o", chart, "--review", review, "--accept-all"),
                         reference=reader == "python")
                    record.update(_check_edit(chart, review, expected, case == "conflict"))
                    emitted_view = "tabular" if view == "bubble" else "bubble"
                    rebuilt = output / f"{stem}-rebuilt.pptx"
                    _run(read_command, ("pptx", "export", chart, "--view", emitted_view, "-o", rebuilt),
                         reference=reader == "python")
                    repeat, repeated_review = output / f"{stem}-repeat.scjson", output / f"{stem}-repeat.json"
                    _run(reference, ("pptx", "import", rebuilt, "-o", repeat, "--review", repeated_review), reference=True)
                    _check_import(repeat, repeated_review, json.loads(chart.read_bytes()), emitted_view)
                    record["repeat_changes"] = 0
                except (ValueError, TypeError, KeyError, RuntimeError, OSError, subprocess.TimeoutExpired) as exc:
                    failures += 1
                    record["error"] = str(exc)
    report = {**_reference_identity(), "candidate_command": candidate, "cases": records, "failures": failures}
    (output / "results.json").write_text(json.dumps(report, indent=2)+"\n", encoding="utf-8")
    print(f"{len(records)} records, {failures} failures. See {output / 'results.json'}")
    return bool(failures)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="Fresh directory for this edited exchange receipt.")
    parser.add_argument("--candidate-command", type=_command, required=True)
    options = parser.parse_args()
    raise SystemExit(run(options.output.resolve(), options.candidate_command))
