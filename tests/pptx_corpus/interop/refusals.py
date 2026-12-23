"""Check package admission and explicit fragment scope through the public PPTX CLI.

Agent Name: scjson-pptx-interop-admission-test

Part of the scjson project.
Developed by Softoboros Technology Inc.
Licensed under the BSD 1-Clause License.
"""
from argparse import ArgumentParser
from copy import deepcopy
from io import BytesIO
import json
import os
from pathlib import Path
import posixpath
import subprocess
import sys
from zipfile import ZIP_DEFLATED, ZipFile

from lxml import etree

from check import HERE, REFERENCE, _command, _reference_identity, _run, _same_json
from scjson import pptx_package


def _without_carrier(data):
    """Detach the presentation's baseline relationship while retaining the tagged objects."""
    rel_ns = "{http://schemas.openxmlformats.org/package/2006/relationships}"
    with ZipFile(BytesIO(data)) as source:
        root = etree.fromstring(source.read("_rels/.rels"))
        present, = (rel for rel in root if rel.get("Type", "").endswith("/officeDocument"))
        presentation = present.get("Target").lstrip("/")
        directory, name = posixpath.split(presentation)
        part = posixpath.join(directory, "_rels", name + ".rels")
        relationships = etree.fromstring(source.read(part))
        carrier, = (rel for rel in relationships.findall(rel_ns+"Relationship")
                    if rel.get("Type", "").endswith("/customXml"))
        relationships.remove(carrier)
        presentation_xml = etree.fromstring(source.read(presentation))
        p = pptx_package.P
        for collection in presentation_xml.findall(p+"custDataLst"):
            for entry in collection.findall(p+"custData"):
                if entry.get(pptx_package.RID) == carrier.get("Id"):
                    collection.remove(entry)
            if not len(collection):
                presentation_xml.remove(collection)
        edited_parts = {
            part: relationships,
            presentation: presentation_xml,
        }
        result = BytesIO()
        with ZipFile(result, "w", ZIP_DEFLATED) as edited:
            for path in source.namelist():
                content = (etree.tostring(edited_parts[path], encoding="UTF-8", xml_declaration=True)
                           if path in edited_parts else source.read(path))
                edited.writestr(path, content)
    return result.getvalue()


def _must_refuse(command, source, directory, name, expected_code, flags, *, reference):
    output = directory / f"{name}.scjson"
    environment = dict(os.environ)
    if reference:
        environment["PYTHONPATH"] = str(REFERENCE)
    result = subprocess.run([*command, "pptx", "import", str(source), "-o", str(output), *map(str, flags)],
                            env=environment, check=False, capture_output=True, text=True, encoding="utf-8",
                            errors="replace", timeout=120)
    evidence = {"exit": result.returncode, "observed": result.stderr.strip(), "wrote_output": output.exists()}
    if result.returncode == 0 or output.exists() or expected_code not in result.stderr:
        raise ValueError(f"Expected {expected_code}, observed {evidence}")
    return evidence


def run(output, candidate):
    """Test attached and detached baseline handling with packages from the reference."""
    output.mkdir(parents=True, exist_ok=False)
    reference = [sys.executable, "-B", "-m", "scjson"]
    fixture = HERE / "nested.scjson"
    intact = output / "intact.pptx"
    baseline = output / "baseline.json"
    _run(reference, ("pptx", "export", fixture, "--view", "both", "-o", intact, "--baseline-out", baseline),
         reference=True)
    data = intact.read_bytes()
    inspection = pptx_package.inspect_package(data)
    fragment = output / "detached.pptx"
    fragment.write_bytes(_without_carrier(data))
    changed = deepcopy(inspection.baseline.manifest())
    changed["instance"] = "7FD18602-EF48-45C0-99A2-42FB3AF2EC24"
    wrong = output / "wrong-baseline.json"
    wrong.write_text(json.dumps(changed), encoding="utf-8")
    selected = [token for binding in inspection.bindings for token in ("--select", binding.key)]
    records = []
    for reader, command in {"python": reference, "candidate": candidate}.items():
        checks = {
            "no-baseline": ("matching-baseline-required", []),
            "wrong-instance": ("export-instance-mismatch", ["--baseline", wrong, "--current", fixture, *selected]),
            "no-current": ("fragment-current-required", ["--baseline", baseline, *selected]),
        }
        for case, (code, flags) in checks.items():
            report = {"reader": reader, "case": case}
            records.append(report)
            try:
                report.update(_must_refuse(command, fragment, output, f"{reader}-{case}", code, flags,
                                           reference=reader == "python"))
            except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
                report["error"] = str(exc)
        report = {"reader": reader, "case": "matching-fragment"}
        records.append(report)
        try:
            review = output / f"{reader}-scoped.json"
            recovered = output / f"{reader}-scoped.scjson"
            _run(command, ("pptx", "import", fragment, "--baseline", baseline, "--current", fixture,
                           *selected, "-o", recovered, "--review", review), reference=reader == "python")
            result = json.loads(review.read_bytes())
            if result["scope"] != "selected" or any(result[key] for key in ("changes", "conflicts", "diagnostics")):
                raise ValueError(f"Expected a clean scoped preview: {result}")
            if not _same_json(json.loads(recovered.read_bytes()), json.loads(fixture.read_bytes())):
                raise ValueError("Scoped preview changed the supplied chart.")
            report.update(scope="selected", changes=0)
        except (OSError, ValueError, RuntimeError, KeyError, subprocess.TimeoutExpired) as exc:
            report["error"] = str(exc)
    failures = sum("error" in row for row in records)
    report = {**_reference_identity(), "candidate_command": candidate, "checks": records, "failures": failures}
    (output / "results.json").write_text(json.dumps(report, indent=2)+"\n", encoding="utf-8")
    print(f"{len(records)} admission checks, {failures} failures. See {output / 'results.json'}")
    return bool(failures)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--candidate-command", type=_command, required=True)
    options = parser.parse_args()
    raise SystemExit(run(options.output.resolve(), options.candidate_command))
