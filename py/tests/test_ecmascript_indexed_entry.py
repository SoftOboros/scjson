"""Exercise indented ECMAScript entry writes through both file loaders.

Agent Name: ecmascript-indexed-entry

Part of the scjson project.
Developed by Softoboros Technology Inc.
Licensed under the BSD 1-Clause License.
"""

import pytest

from scjson.context import DocumentContext, ExecutionMode
from scjson.events import Event
from scjson.SCXMLDocumentHandler import SCXMLDocumentHandler


@pytest.mark.parametrize("route", ["xml", "scjson"])
def test_indented_script_appends_and_replaces_at_zero(route, tmp_path):
    """Observe empty, appended, and replaced array values and the event hold."""
    xml = """<scxml xmlns="http://www.w3.org/2005/07/scxml" version="1.0"
                   initial="empty" datamodel="ecmascript">
      <datamodel><data id="slots" expr="[]"/><data id="i" expr="0"/></datamodel>
      <state id="empty"><transition event="go" target="first"/></state>
      <state id="first">
        <onentry><script><![CDATA[
          slots[i] = 1;
        ]]></script></onentry>
        <transition event="next" target="second"/>
      </state>
      <state id="second">
        <onentry><script><![CDATA[
          slots[i] = -2.5;
        ]]></script></onentry>
      </state>
    </scxml>"""
    if route == "xml":
        file = tmp_path / "chart.scxml"
        file.write_text(xml, encoding="utf-8")
        load = DocumentContext.from_xml_file
    else:
        file = tmp_path / "chart.scjson"
        file.write_text(SCXMLDocumentHandler().xml_to_json(xml), encoding="utf-8")
        load = DocumentContext.from_json_file
    context = load(file, execution_mode=ExecutionMode.STRICT)
    assert context.data_model == {"slots": [], "i": 0} and not context.events
    for event, state, values, fired in (("go", "first", [1], True), ("next", "second", [-2.5], True),
                                         ("next", "second", [-2.5], False)):
        assert bool(context.trace_step(Event(name=event))["firedTransitions"]) == fired
        assert context.configuration == {"__scxml_root__", state}
        assert context.data_model == {"slots": values, "i": 0} and not context.events
