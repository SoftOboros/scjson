"""Check independent PPTX writers and readers against the Python reference.

Agent Name: scjson-pptx-interop-test

Part of the scjson project.
Developed by Softoboros Technology Inc.
Licensed under the BSD 1-Clause License.
"""
from argparse import ArgumentParser
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import subprocess
import sys

from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE
from pptx.oxml.ns import qn

from scjson import pptx_package


HERE = Path(__file__).resolve().parent
REFERENCE = Path(os.environ.get("SCJSON_PPTX_REFERENCE", HERE.parents[2] / "py")).resolve()
if Path(pptx_package.__file__).resolve().parent.parent != REFERENCE:
    raise RuntimeError("Set PYTHONPATH to the same scjson Python source as SCJSON_PPTX_REFERENCE.")
VIEWS = {"tabular": {"TABULAR"}, "bubble": {"BUBBLE"}, "both": {"TABULAR", "BUBBLE"}}


def _digest(data):
    return sha256(data).hexdigest()


def _reference_identity():
    names = ("cli.py", "pptx_cli.py", "pptx_package.py", "pptx_layout.py", "pptx_render.py")
    return {"reference_root": str(REFERENCE),
            "reference_cli_in_process": os.environ.get("SCJSON_PPTX_REFERENCE_IN_PROCESS") == "1",
            "reference_source": {name: _digest((REFERENCE / "scjson" / name).read_bytes()) for name in names}}


def _same_json(actual, expected):
    if type(actual) is not type(expected):
        return type(actual) in (int, float) and type(expected) in (int, float) and actual == expected
    if isinstance(expected, dict):
        return actual.keys() == expected.keys() and all(_same_json(actual[key], value) for key, value in expected.items())
    if isinstance(expected, list):
        return len(actual) == len(expected) and all(_same_json(left, right) for left, right in zip(actual, expected))
    return actual == expected


def _command(value):
    command = json.loads(value)
    if not isinstance(command, list) or not command or any(not isinstance(arg, str) or not arg for arg in command):
        raise ValueError("The candidate command must be a JSON array of nonempty argument strings.")
    return command


def _run(command, args, *, reference):
    if reference and os.environ.get("SCJSON_PPTX_REFERENCE_IN_PROCESS") == "1":
        from click.testing import CliRunner
        from scjson.cli import main

        result = CliRunner().invoke(main, list(map(str, args)))
        if result.exit_code:
            raise RuntimeError(f"{args[1]} failed ({result.exit_code}): {result.output.strip()}")
        return
    environment = dict(os.environ)
    if reference:
        environment["PYTHONPATH"] = str(REFERENCE)
    result = subprocess.run([*command, *map(str, args)], env=environment, check=False,
                            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
    if result.returncode:
        raise RuntimeError(f"{args[1]} failed ({result.returncode}): {result.stderr.strip()}\n{result.stdout.strip()}")


def _shapes(shapes):
    for shape in shapes:
        yield shape
        if shape.shape_type == MSO_SHAPE_TYPE.GROUP:
            yield from _shapes(shape.shapes)


def _check_deck(data, expected, view, *, nested):
    inspection = pptx_package.inspect_package(data)
    manifest = inspection.baseline.manifest()
    if inspection.scope != "complete" or set(manifest["views"]) != VIEWS[view]:
        raise ValueError(f"Expected a complete {view} export.")
    if not _same_json(list(map(json.loads, inspection.chart_payloads.values())), [expected]):
        raise ValueError("The exported package carries different canonical chart data.")
    presentation = Presentation(BytesIO(data))
    slides = {str(slide.part.partname).lstrip("/"): {str(s.shape_id): s for s in _shapes(slide.shapes)}
              for slide in presentation.slides}
    objects = manifest["objects"]
    pair_members = {key for pair in manifest["pairs"].values() for key in pair}
    if set(inspection.destinations) != pair_members:
        raise ValueError("The saved package has missing pair destinations.")
    if nested and "BUBBLE" in VIEWS[view] and not any(objects[key]["view"] == "BUBBLE" for key in pair_members):
        raise ValueError("The nested reference must render both ends of a bubble continuation.")
    tables = 0
    mixed_paths = 0
    for binding in inspection.bindings:
        shape = slides[binding.slide_part][binding.shape_id]
        obj = objects[binding.key]
        if obj["view"] == "TABULAR" and obj["role"] == "TABLE" and shape.has_table:
            tables += 1
        if obj["view"] == "BUBBLE" and obj["role"] == "ROUTE":
            elements = {element.tag for element in shape._element.iter()}
            if {qn("a:lnTo"), qn("a:cubicBezTo")} <= elements:
                mixed_paths += 1
        if binding.key in pair_members:
            target = shape.click_action.target_slide
            if target is None or str(target.part.partname).lstrip("/") != inspection.destinations[binding.key]:
                raise ValueError(f"Wrong saved hyperlink on {binding.key}.")
    if nested and (("TABULAR" in VIEWS[view] and not tables) or ("BUBBLE" in VIEWS[view] and not mixed_paths)):
        raise ValueError("The nested fixture must carry a native table or a native mixed line and cubic path for its view.")
    return {"sha256": _digest(data), "slides": len(slides), "paired_links": len(pair_members),
            "native_tables": tables, "native_mixed_paths": mixed_paths}


def _check_import(chart_file, review_file, expected, view):
    if not _same_json(json.loads(chart_file.read_bytes()), expected):
        raise ValueError("Recovered chart differs from the shared input.")
    review = json.loads(review_file.read_bytes())
    if review["scope"] != "complete" or set(review["views"]) != VIEWS[view]:
        raise ValueError("Import review has the wrong view or incomplete scope.")
    if any(review[name] for name in ("changes", "conflicts", "diagnostics")):
        raise ValueError(f"Unedited deck produced a nonempty review: {review}")


def run(output, candidate, charts):
    """Run both writers against both readers with isolated output files."""
    output.mkdir(parents=True, exist_ok=False)
    reference = [sys.executable, "-B", "-m", "scjson"]
    lanes = {"python": reference, "candidate": candidate}
    rows = []
    failures = 0
    for ordinal, chart in enumerate(charts, 1):
        payload = chart.read_bytes()
        expected = json.loads(payload)
        for view in VIEWS:
            folder = output / f"{ordinal:02}-{chart.stem}" / view
            folder.mkdir(parents=True)
            for writer, command in lanes.items():
                deck = folder / f"{writer}.pptx"
                row = {"source": str(chart), "source_sha256": _digest(payload), "view": view, "writer": writer,
                       "readers": {}}
                rows.append(row)
                try:
                    _run(command, ("pptx", "export", chart, "--view", view, "-o", deck), reference=writer == "python")
                    row["package"] = _check_deck(deck.read_bytes(), expected, view, nested=chart == HERE / "nested.scjson")
                except (ValueError, KeyError, OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
                    row["error"] = str(exc)
                    failures += 1
                    continue
                for reader, command in lanes.items():
                    imported = folder / f"{writer}-to-{reader}.scjson"
                    review = folder / f"{writer}-to-{reader}.json"
                    try:
                        _run(command, ("pptx", "import", deck, "-o", imported, "--review", review),
                             reference=reader == "python")
                        _check_import(imported, review, expected, view)
                        row["readers"][reader] = {"exact_chart": True, "review_changes": 0}
                    except (ValueError, OSError, KeyError, RuntimeError, subprocess.TimeoutExpired) as exc:
                        row["readers"][reader] = {"error": str(exc)}
                        failures += 1
    result = {**_reference_identity(), "candidate_command": candidate, "cases": rows, "failures": failures}
    (output / "results.json").write_text(json.dumps(result, indent=2, ensure_ascii=False)+"\n", encoding="utf-8")
    print(f"{len(rows)} attempted exports, {sum(len(row['readers']) for row in rows)} attempted imports, "
          f"{failures} failures. See {output / 'results.json'}")
    return bool(failures)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="New directory for this isolated receipt.")
    parser.add_argument("--candidate-command", type=_command, required=True,
                        help="JSON argument vector for the candidate CLI, before its pptx subcommand.")
    parser.add_argument("--chart", type=Path, action="append", help="Canonical SCJSON. Defaults to the nested fixture.")
    choices = parser.parse_args()
    charts = [chart.resolve() for chart in (choices.chart or [HERE / "nested.scjson"])]
    raise SystemExit(run(choices.output.resolve(), choices.candidate_command, charts))
