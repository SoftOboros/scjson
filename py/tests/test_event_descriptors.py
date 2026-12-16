"""SCXML event descriptor matching through both public document loaders.

Agent Name: event-descriptor-regression

Part of the scjson project.
Developed by Softoboros Technology Inc.
Licensed under the BSD 1-Clause License.
"""

from pathlib import Path

import pytest

from scjson.SCXMLDocumentHandler import SCXMLDocumentHandler
from scjson.context import DocumentContext
from scjson.events import Event


@pytest.mark.parametrize("format_name", ["xml", "scjson"])
@pytest.mark.parametrize(
    ("descriptor", "event", "matched"),
    [
        ("go", "go", True),
        ("go", "go.now.fast", True),
        ("go.now", "go.now.fast", True),
        ("go.now", "go.nowhere", False),
        ("go", "Go.now", False),
        ("go.", "go", True),
        ("go.", "go.now", True),
        ("go.*", "go", True),
        ("go.*", "go.now.fast", True),
        ("go.*", "gone", False),
        ("stop reset.done", "reset.done.fast", True),
        ("stop reset.done", "reset", False),
        ("*", "anything.at.all", True),
    ],
)
def test_descriptor_matches_whole_event_tokens(
    tmp_path: Path, format_name: str, descriptor: str, event: str, matched: bool
) -> None:
    """Check the state and the selected transition under the same external event."""
    xml = (
        '<scxml xmlns="http://www.w3.org/2005/07/scxml" version="1.0" initial="waiting">'
        f'<state id="waiting"><transition event="{descriptor}" target="done"/></state>'
        '<final id="done"/></scxml>'
    )
    if format_name == "xml":
        path = tmp_path / "machine.scxml"
        path.write_text(xml, encoding="utf-8")
        machine = DocumentContext.from_xml_file(path)
    else:
        path = tmp_path / "machine.scjson"
        path.write_text(SCXMLDocumentHandler().xml_to_json(xml), encoding="utf-8")
        machine = DocumentContext.from_json_file(path)

    assert machine.trace_step()["configuration"] == ["waiting"]
    trace = machine.trace_step(Event(name=event))
    assert trace["configuration"] == (["done"] if matched else ["waiting"])
    assert [t["event"] for t in trace["firedTransitions"]] == ([descriptor] if matched else [])


@pytest.mark.parametrize("format_name", ["xml", "scjson"])
@pytest.mark.parametrize(
    ("event", "leaf", "sources"),
    [
        ("wire.break", "next", ["waiting"]),
        ("wire.ack", "aborted", ["attempt"]),
        ("wire.break.extra", "aborted", ["attempt"]),
        ("wireless.ack", "waiting", []),
        ("Wire.ack", "waiting", []),
    ],
)
def test_parent_descriptor_after_guarded_child(
    tmp_path: Path, format_name: str, event: str, leaf: str, sources: list[str]
) -> None:
    """Exercise child priority and parent fallback for a bare descriptor in a list."""
    xml = """<scxml xmlns="http://www.w3.org/2005/07/scxml" version="1.0"
                 datamodel="ecmascript" initial="attempt">
      <state id="attempt" initial="waiting">
        <transition event="wire timeout" target="aborted"/>
        <state id="waiting">
          <transition event="wire.break" cond="_event.name === 'wire.break'" target="next"/>
        </state>
        <state id="next"/>
      </state>
      <state id="aborted"/>
    </scxml>"""
    if format_name == "xml":
        path = tmp_path / "nested.scxml"
        path.write_text(xml, encoding="utf-8")
        machine = DocumentContext.from_xml_file(path)
    else:
        path = tmp_path / "nested.scjson"
        path.write_text(SCXMLDocumentHandler().xml_to_json(xml), encoding="utf-8")
        machine = DocumentContext.from_json_file(path)

    assert machine.trace_step()["configuration"] == ["waiting"]
    trace = machine.trace_step(Event(name=event))
    assert trace["configuration"] == [leaf]
    assert [transition["source"] for transition in trace["firedTransitions"]] == sources
