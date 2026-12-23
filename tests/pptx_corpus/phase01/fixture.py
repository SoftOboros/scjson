"""Build a portable baseline and check it independently of the Office object model.

Agent Name: scjson-pptx-carrier-trial

Part of the scjson project.
Developed by Softoboros Technology Inc.
Licensed under the BSD 1-Clause License.
"""
import argparse
from base64 import b64decode, b64encode
from hashlib import sha256
import json
from pathlib import Path
import posixpath
from xml.etree import ElementTree as ET
from zipfile import ZipFile

NS = "urn:scjson:pptx:baseline:1"
PK = "{http://schemas.openxmlformats.org/package/2006/relationships}"
REL = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
PML = "{http://schemas.openxmlformats.org/presentationml/2006/main}"
DRAW = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
MB = 1024 ** 2
INSTANCE = "6E8C4922-2CAA-428F-86F4-B893AC01AE4A"
OTHER = "80EB34BA-A056-41E3-87B7-15143C5E407F"
SOURCE = """<scxml xmlns="http://www.w3.org/2005/07/scxml" version="1.0" name="Carrier">
  <state id="Ready"><transition event="go" target="Done"/></state>
  <final id="Done"/>
</scxml>"""


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode()


def digest(payload):
    return sha256(payload).hexdigest().upper()


def fixture(out):
    """Write the SCJSON converter's unmodified output and the proposed carrier."""
    from scjson.SCXMLDocumentHandler import SCXMLDocumentHandler
    chart = SCXMLDocumentHandler().xml_to_json(SOURCE).encode("utf-8")
    for prefix, instance in (("source", INSTANCE), ("other", OTHER)):
        objects = {
            "OUT": {"role": "OUTPUT", "sheet": "A", "view": "BUBBLE", "pair": "READY/0/DONE",
                    "position": [300.25, 200]},
            "IN": {"role": "INPUT", "sheet": "B", "view": "BUBBLE", "pair": "READY/0/DONE",
                   "position": [90, 140]},
            "TABLE": {"role": "TABLE", "sheet": "T", "view": "TABULAR", "position": [75, 110]},
        }
        for key, obj in objects.items():
            obj["chart"] = "Carrier"
            obj["host"] = ({"source": ["Ready"], "transition": 0, "target": 0, "target_id": "Done"}
                           if key in ("OUT", "IN") else {"state": ["Ready"]})
        manifest = {"version": 1, "instance": instance, "scope": "complete", "views": ["BUBBLE", "TABULAR"],
                    "roots": ["Carrier"],
                    "charts": [{"id": "Carrier", "encoding": "base64", "digest": digest(chart),
                                "scjson": b64encode(chart).decode()}],
                    "objects": objects,
                    "pairs": {"READY/0/DONE": ["OUT", "IN"]},
                    "positions": {"bubble": {"Ready": [31.25, 60.125], "Done": [80, 45]},
                                  "table": {"origin": [75, 110], "widths": [122.5, 250.125]}}}
        blob = encode(manifest)
        root = ET.Element("baseline", xmlns=NS, version="1", sha256=digest(blob), encoding="base64")
        root.text = b64encode(blob).decode()
        (out/f"{prefix}-baseline.xml").write_bytes(ET.tostring(root, encoding="utf-8"))
        (out/f"{prefix}-manifest.json").write_bytes(blob)
    (out/"carrier.scjson").write_bytes(chart)


def bounded_xml(data):
    if b"<!DOCTYPE" in data.upper():
        raise ValueError("document-type")
    return ET.fromstring(data)


def resolve(part, destination):
    target = posixpath.normpath(posixpath.join(posixpath.dirname(part), destination))
    if target.startswith("../") or target in ("..", "."):
        raise ValueError("outside-package")
    return target.lstrip("/")


def relations(zipfile, part):
    directory, name = posixpath.split(part)
    rels = posixpath.join(directory, "_rels", name + ".rels")
    if rels not in zipfile.namelist():
        return {}
    return {
        x.attrib["Id"]: (x.attrib["Type"], resolve(part, x.attrib["Target"]))
        for x in bounded_xml(zipfile.read(rels)).findall(PK+"Relationship")
        if x.get("TargetMode") != "External"
    }


def carrier(data):
    tree = bounded_xml(data)
    if tree.tag != f"{{{NS}}}baseline":
        return None
    if tree.get("version") != "1" or tree.get("encoding") != "base64":
        raise ValueError("unsupported-baseline-version")
    blob = b64decode(tree.text, validate=True)
    if digest(blob) != tree.get("sha256"):
        raise ValueError("baseline-digest-mismatch")
    manifest = json.loads(blob)
    if manifest.get("version") != 1:
        raise ValueError("unsupported-manifest-version")
    for chart in manifest["charts"]:
        if chart["encoding"] != "base64" or digest(b64decode(chart["scjson"], validate=True)) != chart["digest"]:
            raise ValueError("chart-digest-mismatch")
    return blob, manifest


def read_deck(file):
    """Read presentation-rooted custom XML and native identities, rather than trusting Office counts."""
    if file.stat().st_size > 32*MB:
        raise ValueError("package-size")
    with ZipFile(file) as z:
        names = z.namelist()
        if len(names) != len(set(names)) or len(names) > 4096 or sum(x.file_size for x in z.infolist()) > 128*MB:
            raise ValueError("package-parts")
        presentation = "ppt/presentation.xml"
        p = bounded_xml(z.read(presentation))
        present_links = relations(z, presentation)
        parts = []
        for kind, target in present_links.values():
            if kind.endswith("/customXml") and (result := carrier(z.read(target))):
                parts.append((target, result))
        if len(parts) > 1:
            raise ValueError("multiple-baselines")
        objects, order, links = [], [], {}
        for slide in p.findall(f"{PML}sldIdLst/{PML}sldId"):
            _, part = present_links[slide.attrib[REL+"id"]]
            order.append(part)
            s = bounded_xml(z.read(part))
            slide_links = relations(z, part)
            namespaced_tags = []
            for native in s.find(f"{PML}cSld/{PML}spTree"):
                props = native.find(f".//{PML}nvPr/{PML}custDataLst/{PML}tags")
                if props is None:
                    continue
                _, target = slide_links[props.attrib[REL+"id"]]
                tags = {t.attrib["name"]: t.attrib["val"] for t in bounded_xml(z.read(target))}
                if "SCJSON_INSTANCE" not in tags:
                    continue
                shapes = native.findall(f".//{PML}cNvPr")
                place = native.find(f".//{DRAW}xfrm/{DRAW}off")
                if place is None:
                    place = native.find(f".//{PML}xfrm/{DRAW}off")
                obj = {"tags": tags, "position": [int(place.attrib[k])/12700 for k in ("x", "y")],
                       "shape": shapes[0].attrib["id"]}
                namespaced_tags.append(obj)
                link = shapes[0].find(DRAW+"hlinkClick")
                if link is not None and link.get(REL+"id") in slide_links:
                    _, target = slide_links[link.get(REL+"id")]
                    links[tags["SCJSON_OBJECT"]] = target
            for obj in namespaced_tags:
                objects.append(obj | {"slide": part})
        return (parts[0] if parts else (None, None)), objects, order, links


def preview(file, *, baseline=None, objects=None):
    """Require exact package identity and complete requested scope before exposing observations."""
    (part, attached), found, _, _ = read_deck(file)
    if attached:
        blob, manifest = attached
    elif baseline is not None and objects:
        blob = baseline.read_bytes()
        manifest = json.loads(blob)
    else:
        raise ValueError("matching-baseline-required")
    if not found or any(x["tags"]["SCJSON_INSTANCE"] != manifest["instance"] for x in found):
        raise ValueError("export-instance-mismatch")
    if any(x["tags"]["SCJSON_BASELINE"] != digest(blob) for x in found):
        raise ValueError("baseline-digest-mismatch")
    actual = {x["tags"]["SCJSON_OBJECT"]: x for x in found}
    if len(actual) != len(found):
        raise ValueError("duplicate-object")
    requested = set(manifest["objects"]) if objects is None else set(objects)
    if set(actual) != requested:
        raise ValueError("requested-scope-mismatch")
    changes = []
    for key, item in actual.items():
        authored = manifest["objects"][key]
        if any(item["tags"].get("SCJSON_"+field.upper(), "") != authored.get(field, "")
               for field in ("view", "sheet", "role", "pair")):
            raise ValueError("object-identity-mismatch")
        for axis, before, after in zip(("x", "y"), authored["position"], item["position"], strict=True):
            if abs(before-after) > .01:
                changes.append({"object": key, "axis": axis, "beforePt": before, "afterPt": after})
    return {"scope": "complete" if objects is None else "selected", "part": part,
            "charts": manifest["charts"] if attached else [],
            "positions": manifest["positions"], "changes": changes}


def verify(out):
    baseline = out/"source-manifest.json"
    chart = (out/"carrier.scjson").read_bytes()
    receipt = {}
    for name in ("source", "reopened", "reordered", "selected", "selected-table", "shape-paste", "table-paste",
                 "slide-paste", "paired-paste", "rebound", "mixed", "duplicate"):
        file = out/f"{name}.pptx"
        (part, attached), found, order, links = read_deck(file)
        receipt[name] = {"fileSHA256": digest(file.read_bytes()), "baselinePart": part,
                         "baselineSHA256": digest(attached[0]) if attached else None,
                         "objects": found, "slideOrder": order, "nativeLinkParts": links}
    for name in ("source", "reopened", "reordered"):
        data = preview(out/f"{name}.pptx")
        assert data["part"] and not data["changes"]
        assert b64decode(data["charts"][0]["scjson"]) == chart
        assert data["positions"] == json.loads(baseline.read_bytes())["positions"]
        row = receipt[name]
        assert row["baselineSHA256"] == digest(baseline.read_bytes())
        by_id = {x["tags"]["SCJSON_OBJECT"]:x["slide"] for x in row["objects"]}
        assert row["nativeLinkParts"] == {"OUT": by_id["IN"], "IN": by_id["OUT"]}
    for name, scope in (("selected", {"OUT", "IN"}), ("selected-table", {"TABLE"})):
        selected = preview(out/f"{name}.pptx", objects=scope)
        assert selected["part"] and selected["positions"] == json.loads(baseline.read_bytes())["positions"]
        assert b64decode(selected["charts"][0]["scjson"]) == chart and not selected["changes"]

    def refuses(name, diagnostic, **args):
        try:
            preview(out/f"{name}.pptx", **args)
        except ValueError as exc:
            assert str(exc) == diagnostic, (name, str(exc))
            receipt[name].setdefault("refusals", []).append(diagnostic)
        else:
            raise AssertionError(f"Unexpectedly accepted {name}")

    refuses("selected", "requested-scope-mismatch")
    refuses("selected-table", "requested-scope-mismatch")
    refuses("mixed", "export-instance-mismatch")
    refuses("duplicate", "duplicate-object")
    wrong = out/"wrong-digest.json"
    changed = json.loads(baseline.read_bytes())
    changed["positions"]["bubble"]["Ready"][0] += 1
    wrong.write_bytes(encode(changed))
    for name, key, delta in (("shape-paste", "OUT", 18), ("table-paste", "TABLE", 0), ("slide-paste", "OUT", 0)):
        scope = {key}
        assert receipt[name]["baselinePart"] is None
        refuses(name, "matching-baseline-required")
        refuses(name, "matching-baseline-required", baseline=baseline)
        refuses(name, "export-instance-mismatch", baseline=out/"other-manifest.json", objects=scope)
        refuses(name, "baseline-digest-mismatch", baseline=wrong, objects=scope)
        recovered = preview(out/f"{name}.pptx", baseline=baseline, objects=scope)
        assert recovered["scope"] == "selected" and not recovered["part"] and not recovered["charts"]
        assert recovered["changes"] == ([{"object": "OUT", "axis": "x", "beforePt": 300.25, "afterPt": 318.25}] if delta else [])
        receipt[name]["matchedBaselinePreview"] = {"scope": recovered["scope"], "changes": recovered["changes"]}
    for name in ("paired-paste", "rebound"):
        assert receipt[name]["baselinePart"] is None
        refuses(name, "matching-baseline-required")
        recovered = preview(out/f"{name}.pptx", baseline=baseline, objects={"OUT", "IN"})
        assert not recovered["changes"]
    rebound = receipt["rebound"]
    bound = {x["tags"]["SCJSON_OBJECT"]: x["slide"] for x in rebound["objects"]}
    assert rebound["nativeLinkParts"] == {"OUT": bound["IN"], "IN": bound["OUT"]}
    native = json.loads((out/"native.json").read_text(encoding="utf-8-sig"))
    assert native["reordered"] == native["initialOrder"][-1:] + native["initialOrder"][:-1]
    for case in ("linksAfterReopen", "linksAfterReorder", "linksAfterRebuild"):
        assert len(native[case]) == 2
        assert all(hop["expectedSlideID"] == hop["observedSlideID"] for hop in native[case])
    (out/"package-readback.json").write_bytes(json.dumps(receipt, indent=2).encode()+b"\n")
    print("Phase 01 carrier, identities, link targets and refusal controls passed.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["prepare", "verify", "embed", "verify-codec"])
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    if args.action == "prepare":
        fixture(args.output)
    elif args.action == "verify":
        verify(args.output)
    else:
        from scjson.pptx_package import Baseline, PackageError, embed_baseline, inspect_package

        def read(name):
            return (args.output / name).read_bytes()

        baseline = Baseline(read("source-manifest.json"))
        if args.action == "embed":
            for name in ("source", "other"):
                manifest = Baseline(read(f"{name}-manifest.json"))
                (args.output/f"{name}.pptx").write_bytes(embed_baseline(read(f"{name}-template.pptx"), manifest))
        else:
            verify(args.output)  # Independent readback remains the evidence oracle.
            receipt = {"baseline": baseline.digest, "cases": {}}
            for name, selected in (("source", None), ("reopened", None), ("reordered", None),
                                    ("selected", {"OUT", "IN"}), ("selected-table", {"TABLE"}),
                                    ("shape-paste", {"OUT"}), ("table-paste", {"TABLE"}),
                                    ("slide-paste", {"OUT"}), ("rebound", {"OUT", "IN"})):
                data = read(name+".pptx")
                fragment = name.endswith("-paste") or name == "rebound"
                result = inspect_package(data, baseline=baseline if fragment else None, selected_objects=selected)
                assert result.baseline.payload == baseline.payload
                assert result.chart_payloads == ({} if fragment else {"Carrier": read("carrier.scjson")})
                assert {x.key for x in result.bindings} == (selected or {"OUT", "IN", "TABLE"})
                assert len(result.destinations) == (2 if "IN" in {x.key for x in result.bindings} else 0)
                receipt["cases"][name] = {"scope": result.scope, "objects": [x.key for x in result.bindings],
                                           "destinations": result.destinations}
            for name, expect in (("shape-paste", "matching-baseline-required"),
                                 ("mixed", "export-instance-mismatch"), ("duplicate", "duplicate-object")):
                try:
                    inspect_package(read(name+".pptx"))
                except PackageError as exc:
                    assert exc.code == expect
                    receipt["cases"].setdefault(name, {})["refusal"] = exc.code
                else:
                    raise AssertionError(f"Unexpectedly admitted {name}")
            (args.output/"codec-readback.json").write_bytes(json.dumps(receipt, indent=2).encode()+b"\n")
