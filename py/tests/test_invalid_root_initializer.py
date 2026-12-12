"""
Agent Name: startup-error-regression

Part of the scjson project.
Developed by Softoboros Technology Inc.
Licensed under the BSD 1-Clause License.

Verify that an invalid early-bound Python initializer declares an assignable location.
"""

from pathlib import Path

import pytest

from scjson.SCXMLDocumentHandler import SCXMLDocumentHandler
from scjson.context import DocumentContext


ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize("route", ["xml", "scjson"])
@pytest.mark.parametrize("invalid", [True, False])
def test_original_277_and_valid_control(route, invalid, tmp_path, monkeypatch):
    path = ROOT / "tutorial/Tests/python/W3C/Mandatory/Auto/test277.scxml"
    xml = path.read_text(encoding="utf8")
    if not invalid:
        assert xml.count('expr="1 = 1"') == 1
        xml = xml.replace('expr="1 = 1"', 'expr="0"')
    monkeypatch.setattr("scjson.context.time.monotonic", lambda: 0.0)
    if route == "xml":
        path = tmp_path / "case.scxml"
        path.write_text(xml, encoding="utf8")
        machine = DocumentContext.from_xml_file(path)
    else:
        path = tmp_path / "case.scjson"
        path.write_text(SCXMLDocumentHandler().xml_to_json(xml), encoding="utf8")
        machine = DocumentContext.from_json_file(path)
    if invalid:
        assert "Var1" in machine.data_model and machine.data_model["Var1"] is None
        first = machine.trace_step()
        assert [t["source"] for t in first["firedTransitions"]] == ["s0", "s1"]
        assert machine.data_model["Var1"] == 1
        assert "pass" in machine.configuration
    else:
        assert not machine.events and "s0" in machine.configuration
        machine.advance_time(1)
        machine.trace_step()
        assert "fail" in machine.configuration
