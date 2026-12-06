"""Test the portable PPTX carrier independently of desktop PowerPoint.

Agent Name: scjson-pptx-package-tests

Part of the scjson project.
Developed by Softoboros Technology Inc.
Licensed under the BSD 1-Clause License.
"""

from base64 import b64encode
from hashlib import sha256
from io import BytesIO
import json
from zipfile import ZipFile

from lxml import etree as ET
import pytest

from scjson.pptx_package import Baseline, PackageError, embed_baseline, inspect_package

R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
P = "{http://schemas.openxmlformats.org/presentationml/2006/main}"
PK = "{http://schemas.openxmlformats.org/package/2006/relationships}"
TYPES = "{http://schemas.openxmlformats.org/package/2006/content-types}"
CHART = b'{"state":[{"id":"Ready","transition":[{"event":"go","target":["Done"]}]}],"final":[{"id":"Done"}]}'
INSTANCE = "6E8C4922-2CAA-428F-86F4-B893AC01AE4A"


def baseline(*, instance=INSTANCE, position=10, omitted=()):
    return Baseline(json.dumps({
        "version": 1, "instance": instance, "scope": "selected" if omitted else "complete",
        "views": ["BUBBLE"], "roots": ["chart"],
        "charts": [{"id": "chart", "encoding": "base64", "scjson": b64encode(CHART).decode(),
                    "digest": sha256(CHART).hexdigest().upper()}],
        "objects": {
            key: {"chart": "chart", "host": {"source": ["Ready"], "transition": 0, "target": 0, "target_id": "Done"},
                  "view": "BUBBLE", "sheet": sheet, "role": role, "pair": "PAIR"}
            for key, sheet, role in (("OUT", "A", "OUTPUT"), ("IN", "B", "INPUT"))
        },
        "pairs": {"PAIR": ["OUT", "IN"]}, "omitted": list(omitted),
        "positions": {"bubble": {"Ready": [position, 20]}, "table": {"row": 3}},
    }).encode())


def relationships(*values):
    root = ET.Element(PK+"Relationships")
    for index, (kind, part) in enumerate(values, 1):
        ET.SubElement(root, PK+"Relationship", Id=f"rId{index}", Type=f"{R}/{kind}", Target=part)
    return root


def deck(*objects):
    result = BytesIO()
    rid = f"{{{R}}}id"
    root = ET.Element(P+"presentation")
    slide_list = ET.SubElement(root, P+"sldIdLst")
    for number in range(1, len(objects)+1):
        ET.SubElement(slide_list, P+"sldId", {rid: f"rId{number}"})
    with ZipFile(result, "w") as package:
        parts = {
            "[Content_Types].xml": ET.Element(TYPES+"Types"),
            "_rels/.rels": relationships(("officeDocument", "parts/deck.xml")),
            "parts/deck.xml": root,
            "parts/_rels/deck.xml.rels": relationships(*( ("slide", f"s{i}.xml") for i in range(1, len(objects)+1))),
        }
        for i, tags in enumerate(objects, 1):
            slide = ET.Element(P+"sld")
            shape = ET.SubElement(ET.SubElement(ET.SubElement(slide, P+"cSld"), P+"spTree"), P+"sp")
            native = ET.SubElement(shape, P+"nvSpPr")
            ET.SubElement(native, P+"cNvPr", id="2")
            props = ET.SubElement(native, P+"nvPr")
            ET.SubElement(ET.SubElement(props, P+"custDataLst"), P+"tags", {rid: "rId1"})
            rows = ET.Element(P+"tagLst")
            for name, value in tags.items():
                ET.SubElement(rows, P+"tag", name=name, val=value)
            parts[f"parts/s{i}.xml"] = slide
            parts[f"parts/_rels/s{i}.xml.rels"] = relationships(("tags", f"tag{i}.xml"))
            parts[f"parts/tag{i}.xml"] = rows
        for path, tree in parts.items():
            package.writestr(path, ET.tostring(tree))
    return result.getvalue()


def test_portable_baseline_preserves_chart_and_matches_pair_from_emitted_order():
    base = baseline()
    payload = embed_baseline(deck(base.object_tags("IN"), base.object_tags("OUT")), base)
    result = inspect_package(payload)
    assert result.chart_payloads == {"chart": CHART}
    assert result.scope == "complete"
    assert result.baseline.manifest()["positions"]["table"] == {"row": 3}
    assert result.destinations == {"OUT": "parts/s1.xml", "IN": "parts/s2.xml"}
    assert embed_baseline(payload, base) == payload


def test_pasted_fragment_requires_scope_and_exact_baseline_bytes():
    base = baseline()
    payload = deck(base.object_tags("OUT"))
    with pytest.raises(PackageError, match="matching-baseline-required"):
        inspect_package(payload, baseline=base)
    with pytest.raises(PackageError, match="baseline-digest-mismatch"):
        inspect_package(payload, baseline=baseline(position=11), selected_objects={"OUT"})
    result = inspect_package(payload, baseline=base, selected_objects={"OUT"})
    assert result.scope == "selected" and not result.chart_payloads and not result.destinations


def test_declared_selected_view_can_carry_full_chart_with_an_omitted_partner():
    base = baseline(omitted=("IN",))
    payload = embed_baseline(deck(base.object_tags("OUT")), base)
    result = inspect_package(payload)
    assert result.scope == "selected" and result.chart_payloads == {"chart": CHART}
    assert not result.destinations


def test_foreign_or_duplicate_shapes_refuse_the_fragment():
    base = baseline()
    out = base.object_tags("OUT")
    foreign = baseline(instance="80EB34BA-A056-41E3-87B7-15143C5E407F").object_tags("IN")
    with pytest.raises(PackageError, match="export-instance-mismatch"):
        inspect_package(deck(out, foreign), baseline=base, selected_objects={"OUT", "IN"})
    with pytest.raises(PackageError, match="duplicate-object"):
        inspect_package(deck(out, out), baseline=base, selected_objects={"OUT"})
