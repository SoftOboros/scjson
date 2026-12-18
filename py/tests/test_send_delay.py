"""
Agent Name: conv-j-send-delay-tests

Part of the scjson project.
Developed by Softoboros Technology Inc.
Licensed under the BSD 1-Clause License.

CONV-J acceptance tests for the Python converter, models, schema and XSD patch.

CONV-J (``docs/concepts/SCJSON-CONV-00-CONCEPTS.md``) keeps an absent
``send`` ``delay`` absent and an explicit one, ``0s`` included, unchanged.
These tests cover the CONV-J acceptance list for Python: conversion in both
directions, the keep-empty option, the four model variants, the three schema
copies, the CONV-J-8 XSD patch step, the strict W3C XSD assertions, the
lowered IR, and the zero-delay reading of an absent delay (CONV-J-6).

The converter builds dataclass models, so conversion cases run on both
converter families (``dataclasses`` and ``dataclasses_strict``). The pydantic
models are readers; where a rule concerns reading SCJSON (``null`` means
absent), the pydantic and pydantic_strict models are checked directly.
"""

from __future__ import annotations

import importlib.util
import json
from dataclasses import fields as dataclass_fields
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest
from jsonschema import Draft202012Validator

from scjson import dataclasses, dataclasses_strict, pydantic, pydantic_strict
from scjson.SCXMLDocumentHandler import SCXMLDocumentHandler
from scjson.context import DocumentContext
from scjson.exec_ir import SendNode, lower_document

REPO = Path(__file__).resolve().parents[2]
# The converter builds dataclass models (xsdata needs dataclasses); the pydantic
# models are readers. Conversion cases run on both converter families.
FAMILIES = {"default": dataclasses, "strict": dataclasses_strict}
CONVERTERS = {name: SCXMLDocumentHandler(model_class=module.Scxml) for name, module in FAMILIES.items()}
KEEP_EMPTY = {name: SCXMLDocumentHandler(model_class=module.Scxml, omit_empty=False)
              for name, module in FAMILIES.items()}
HANDLER = CONVERTERS["default"]
READERS = {"default": pydantic, "strict": pydantic_strict}
NS = "{http://www.w3.org/2005/07/scxml}"
DURATION = r"\d*(\.\d+)?(ms|s|m|h|d)"
SCHEMA_COPIES = ("scjson.schema.json", "js/scjson.schema.json",
                 "java/src/main/resources/scjson.schema.json")
XSD_COPIES = ("scxml-module-external.xsd", "scxml-external-strict.xsd")
W3C_DELAY = '<xsd:attribute name="delay" type="Duration.datatype" default="0s"/>'
PATCHED_DELAY = '<xsd:attribute name="delay" type="Duration.datatype"/>'
CONV_J_COMMENT = '<!-- scjson CONV-J-8: W3C default="0s" removed -->'


def chart(send: str) -> str:
    """Return a one-state chart whose entry runs ``send``.

    @param send: the ``<send>`` element markup.
    @returns: an SCXML document string.
    """
    return ('<scxml xmlns="http://www.w3.org/2005/07/scxml" version="1.0" '
            f'initial="a"><state id="a"><onentry>{send}</onentry></state></scxml>')


def json_send(raw: dict) -> dict:
    """Return the first ``send`` object of a document made by :func:`chart`."""
    return raw["state"][0]["onentry"][0]["send"][0]


def xml_send(xml: str) -> ET.Element:
    """Return the first ``<send>`` element of an SCXML string."""
    send = ET.fromstring(xml).find(f".//{NS}send")
    assert send is not None
    return send


def load_patch_step():
    """Import ``py/patch_send_delay.py`` by path; it is a maintenance script."""
    spec = importlib.util.spec_from_file_location("patch_send_delay", REPO / "py" / "patch_send_delay.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


family = pytest.mark.parametrize("family", list(FAMILIES))


# Conversion (each language's CONV-J acceptance list, Python converter)


@family
def test_absent_delay_stays_absent_through_the_round_trip(family):
    """No ``delay`` attribute gives no ``delay`` key, and no attribute back."""
    converter = CONVERTERS[family]
    raw = json.loads(converter.xml_to_json(chart('<send event="e"/>')))
    assert "delay" not in json_send(raw)
    assert "delay" not in xml_send(converter.json_to_xml(json.dumps(raw))).attrib


@family
@pytest.mark.parametrize("delay", ["0s", "2s"])
def test_explicit_delay_is_kept_unchanged(delay, family):
    """An authored delay, ``0s`` included, survives both directions."""
    converter = CONVERTERS[family]
    raw = json.loads(converter.xml_to_json(chart(f'<send event="e" delay="{delay}"/>')))
    assert json_send(raw)["delay"] == delay
    assert xml_send(converter.json_to_xml(json.dumps(raw))).get("delay") == delay


@family
def test_null_delay_is_absent_for_the_converter_and_the_reader(family):
    """``"delay": null`` means absent on both Python paths (CONV-J-4).

    First, the converter path: it reads ``null`` as absent and exports no
    ``delay`` attribute. This part is a control: it passed before CONV-J too,
    because the converter builds dataclass models, which take ``None``
    unchecked, and xsdata leaves out ``None`` attributes. Then the reader
    path: the pydantic model accepts ``null`` and holds ``None``. Before
    CONV-J it rejected ``null`` (``delay: str``); this part covers the change.
    """
    raw = json.loads(CONVERTERS[family].xml_to_json(chart('<send event="e"/>')))
    json_send(raw)["delay"] = None
    assert "delay" not in xml_send(CONVERTERS[family].json_to_xml(json.dumps(raw))).attrib
    doc = READERS[family].Scxml.model_validate(raw)
    assert doc.state[0].onentry[0].send[0].delay is None


@family
def test_delayexpr_without_delay_gets_no_delay(family):
    """A ``delayexpr`` send gains neither a ``delay`` key nor an attribute."""
    converter = CONVERTERS[family]
    raw = json.loads(converter.xml_to_json(chart('<send event="e" delayexpr="\'1s\'"/>')))
    assert "delay" not in json_send(raw)
    exported = xml_send(converter.json_to_xml(json.dumps(raw)))
    assert "delay" not in exported.attrib
    assert exported.get("delayexpr") == "'1s'"


@family
@pytest.mark.parametrize("target", ["#_internal", "_internal"])
def test_internal_target_without_delay_gets_no_delay(target, family):
    """Both spellings of the internal target export without ``delay``."""
    converter = CONVERTERS[family]
    raw = json.loads(converter.xml_to_json(chart(f'<send event="e" target="{target}"/>')))
    assert "delay" not in json_send(raw)
    assert "delay" not in xml_send(converter.json_to_xml(json.dumps(raw))).attrib


@family
def test_keep_empty_never_writes_a_string_for_an_absent_delay(family):
    """With keep-empty, an absent delay is no key or ``null`` (CONV-J-1)."""
    converter = KEEP_EMPTY[family]
    raw = json.loads(converter.xml_to_json(chart('<send event="e"/>')))
    assert json_send(raw).get("delay") is None
    assert "delay" not in xml_send(converter.json_to_xml(json.dumps(raw))).attrib


# The absent-delay rule wherever a send can sit and however it is named. Each
# body is the content of state ``a`` with one send without ``delay``.
# ``<finalize>`` is not listed: SCXML forbids ``<send>`` there.
PLACEMENTS = {
    "transition": '<transition event="go" target="a"><send event="e"/></transition>',
    "onexit": '<onexit><send event="e"/></onexit>',
    "if": '<onentry><if cond="true"><send event="e"/></if></onentry>',
    "foreach": '<onentry><foreach array="[1]" item="x"><send event="e"/></foreach></onentry>',
    "eventexpr": "<onentry><send eventexpr=\"'e'\"/></onentry>",
}
placement = pytest.mark.parametrize("body", list(PLACEMENTS.values()), ids=list(PLACEMENTS))


def all_sends(node) -> list:
    """Return every ``send`` object in a converted document, at any depth."""
    if isinstance(node, list):
        return [s for item in node for s in all_sends(item)]
    if not isinstance(node, dict):
        return []
    found = []
    for key, value in node.items():
        if key == "send":
            found.extend(value if isinstance(value, list) else [value])
        found.extend(all_sends(value))
    return found


def body_chart(body: str) -> str:
    """Return a one-state chart whose state ``a`` holds ``body``."""
    return ('<scxml xmlns="http://www.w3.org/2005/07/scxml" version="1.0" '
            f'initial="a"><state id="a">{body}</state></scxml>')


@placement
@family
def test_absent_delay_gets_no_key_wherever_the_send_sits(body, family):
    """Default output writes no ``delay`` key for any send position (CONV-J-1)."""
    sends = all_sends(json.loads(CONVERTERS[family].xml_to_json(body_chart(body))))
    assert len(sends) == 1
    assert "delay" not in sends[0]


@placement
@family
def test_absent_delay_is_null_with_keep_empty_wherever_the_send_sits(body, family):
    """Keep-empty output writes ``null``, never a string, for any position (CONV-J-1)."""
    sends = all_sends(json.loads(KEEP_EMPTY[family].xml_to_json(body_chart(body))))
    assert len(sends) == 1
    assert sends[0].get("delay") is None


# Models and schema


@pytest.mark.parametrize("module", [pydantic, pydantic_strict, dataclasses, dataclasses_strict],
                         ids=["pydantic", "pydantic_strict", "dataclasses", "dataclasses_strict"])
def test_model_delay_is_optional_with_no_value_default(module):
    """Each model variant defaults ``delay`` to ``None`` and keeps its pattern."""
    send = module.Send()
    assert send.delay is None
    if hasattr(module.Send, "model_fields"):
        field = module.Send.model_fields["delay"]
        if hasattr(field, "xsdata_metadata"):
            metadata = field.xsdata_metadata  # xsdata-pydantic 24.5
        else:
            from xsdata_pydantic.fields import get_metadata

            metadata = get_metadata(field)  # xsdata-pydantic 26.12
    else:
        metadata = next(f.metadata for f in dataclass_fields(module.Send) if f.name == "delay")
    assert metadata.get("pattern") == DURATION


def test_schema_copies_declare_delay_as_string_or_null():
    """The three schema copies agree, carry the CONV-J-4 form, and match the model."""
    content = [(REPO / path).read_bytes() for path in SCHEMA_COPIES]
    assert content[0] == content[1] == content[2]
    spec = json.loads(content[0])["$defs"]["Send"]["properties"]["delay"]
    assert spec == {"anyOf": [{"type": "string"}, {"type": "null"}], "default": None, "title": "Delay"}
    assert spec == pydantic.Scxml.model_json_schema()["$defs"]["Send"]["properties"]["delay"]


@pytest.mark.parametrize("value", ["missing", None, "0s"], ids=["missing", "null", "0s"])
def test_schema_accepts_missing_null_and_explicit_delay(value):
    """The canonical schema accepts all three CONV-J forms."""
    validator = Draft202012Validator(json.loads((REPO / "scjson.schema.json").read_bytes()))
    raw = json.loads(HANDLER.xml_to_json(chart('<send event="e"/>')))
    send = json_send(raw)
    send.pop("delay", None)
    if value != "missing":
        send["delay"] = value
    assert list(validator.iter_errors(raw)) == []


# The CONV-J-8 XSD patch step


def reconstruct_w3c(name: str) -> tuple[str, str]:
    """Undo the CONV-J-8 change on a checked-in XSD copy.

    Checks that the copy carries the patched attribute once, followed on the
    same line by the CONV-J-8 comment, and no W3C default. The comment shares
    the attribute's line, so the undo changes one line and moves none.

    @param name: file name under ``xsd/``.
    @returns: ``(w3c_text, checked_in_text)``.
    """
    checked_in = (REPO / "xsd" / name).read_text(encoding="utf-8")
    assert W3C_DELAY not in checked_in
    assert checked_in.count(PATCHED_DELAY) == 1
    assert checked_in.count(f"{PATCHED_DELAY} {CONV_J_COMMENT}") == 1
    original = checked_in.replace(f"{PATCHED_DELAY} {CONV_J_COMMENT}", W3C_DELAY)
    before, after = original.split("\n"), checked_in.split("\n")
    assert len(before) == len(after)
    assert sum(a != b for a, b in zip(before, after)) == 1
    return original, checked_in


@pytest.mark.parametrize("name", XSD_COPIES)
def test_patch_step_reproduces_the_checked_in_copy_and_is_idempotent(name, tmp_path):
    """Isolate the CONV-J-8 step while retaining the processor validation patch.

    Reapplying the delay patch gives the checked-in bytes, and a
    second run changes nothing.
    """
    original, checked_in = reconstruct_w3c(name)
    step = load_patch_step()
    path = tmp_path / name
    path.write_bytes(original.encode("utf-8"))
    assert step.patch_xsd(path) is True
    assert path.read_bytes() == checked_in.encode("utf-8")
    assert step.patch_xsd(path) is False
    assert path.read_bytes() == checked_in.encode("utf-8")


@pytest.mark.parametrize("count", [0, 2])
def test_patch_step_refuses_anything_but_one_original(count, tmp_path):
    """No original, or two, stops generation with an error."""
    step = load_patch_step()
    path = tmp_path / "scxml-module-external.xsd"
    path.write_text("<xsd:schema>\n" + f"\t\t{W3C_DELAY}\n" * count + "</xsd:schema>\n", encoding="utf-8")
    with pytest.raises(ValueError):
        step.patch_xsd(path)


# The strict W3C XSD (XSD 1.1 assertions)


@pytest.fixture(scope="module")
def strict_xsd():
    """Load ``xsd/scxml-strict.xsd`` as an XSD 1.1 schema."""
    xmlschema = pytest.importorskip("xmlschema")
    return xmlschema.XMLSchema11(str(REPO / "xsd" / "scxml-strict.xsd"))


@pytest.mark.parametrize("use_defaults", [True, False], ids=["defaults", "no-defaults"])
@pytest.mark.parametrize("send", ['<send event="e" delayexpr="\'1s\'"/>', '<send event="e" target="_internal"/>'],
                         ids=["delayexpr", "_internal"])
@family
def test_strict_xsd_accepts_the_python_export(strict_xsd, send, use_defaults, family):
    """The ``delayexpr`` and ``_internal`` exports satisfy the strict assertions."""
    converter = CONVERTERS[family]
    exported = converter.json_to_xml(converter.xml_to_json(chart(send)))
    assert list(strict_xsd.iter_errors(exported, use_defaults=use_defaults)) == []


@pytest.mark.parametrize("use_defaults", [True, False], ids=["defaults", "no-defaults"])
@pytest.mark.parametrize("send", ['<send event="e" delay="1s" delayexpr="\'1s\'"/>',
                                  '<send event="e" target="_internal" delay="1s"/>'],
                         ids=["delay+delayexpr", "_internal+delay"])
def test_strict_xsd_still_rejects_an_authored_delay_conflict(strict_xsd, send, use_defaults):
    """Negative control: an authored ``delay`` still trips the assertions."""
    exported = HANDLER.json_to_xml(HANDLER.xml_to_json(chart(send)))
    assert xml_send(exported).get("delay") == "1s"
    assert list(strict_xsd.iter_errors(exported, use_defaults=use_defaults)) != []


# Lowered IR and engine (CONV-J-6)


def lowered_send(send: str) -> SendNode:
    """Lower a one-send chart and return its ``SendNode``."""
    doc = pydantic.Scxml.model_validate_json(HANDLER.xml_to_json(chart(send)))
    machine, _ = lower_document(doc)
    found = []

    def walk(node):
        if isinstance(node, SendNode):
            found.append(node)
        elif isinstance(node, (list, tuple)):
            for item in node:
                walk(item)
        elif hasattr(node, "__dataclass_fields__"):
            for name in node.__dataclass_fields__:
                walk(getattr(node, name))

    walk(machine)
    assert len(found) == 1
    return found[0]


def test_absent_delay_lowers_to_none():
    """The IR carries no delay for an absent one."""
    assert lowered_send('<send event="e"/>').delay is None


def test_explicit_zero_delay_lowers_unchanged():
    """Negative control: an authored ``0s`` reaches the IR as written."""
    assert lowered_send('<send event="e" delay="0s"/>').delay == "0s"


@pytest.mark.parametrize("path", ["xml", "model"])
def test_absent_delay_is_read_as_zero(path):
    """Negative control: the engine queues an absent-delay send at once."""
    xml = chart('<send event="tick"/>').replace('version="1.0"', 'version="1.0" datamodel="python"')
    if path == "xml":
        ctx = DocumentContext.from_xml_string(xml)
    else:
        ctx = DocumentContext.from_doc(pydantic.Scxml.model_validate_json(HANDLER.xml_to_json(xml)))
    assert not ctx.delayed_events
    evt = ctx.events.pop()
    assert evt is not None and evt.name == "tick"
