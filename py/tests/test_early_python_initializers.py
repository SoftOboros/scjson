"""Agent Name: Codex

Part of the scjson project.
Developed by Softoboros Technology Inc.
Licensed under the BSD 1-Clause License.

Verify early Python declaration error delivery.

Amended for the combined release (owner answer O2, 2026-12-12): lax mode
now also empties the invalid locations and queues the errors (held-line
scope, ERRATA-021), and the error type is an internal event.
"""

import pytest

from scjson.context import DocumentContext
from scjson.events import InitializationErrorEvent, InternalEvent


@pytest.mark.parametrize(
    ("binding", "mode", "empty"),
    [("early", "strict", True), ("late", "strict", False), ("early", "lax", True)],
)
def test_python_initializer_error_precedes_state_entry_raise(binding, mode, empty):
    xml = f"""<scxml xmlns="http://www.w3.org/2005/07/scxml" version="1.0"
     datamodel="python" binding="{binding}" initial="waiting">
      <datamodel>
        <data id="first" expr="1 = 1"/>
        <data id="second" expr="("/>
        <data id="good" expr="42"/>
      </datamodel>
      <state id="waiting">
        <onentry><raise event="other"/></onentry>
      </state>
    </scxml>"""
    context = DocumentContext.from_xml_string(xml, execution_mode=mode)
    assert context.data_model == {
        "first": None if empty else "1 = 1",
        "second": None if empty else "(",
        "good": 42,
    }
    if empty:
        for _ in range(2):
            event = context.events.pop()
            assert isinstance(event, InitializationErrorEvent) and event.name == "error.execution"
            assert isinstance(event, InternalEvent)
    assert context.events.pop().name == "other"
    assert not context.events
