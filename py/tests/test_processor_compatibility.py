"""
Agent Name: processor-compatibility

Part of the scjson project.
Developed by Softoboros Technology Inc.
Licensed under the BSD 1-Clause License.

Keep processor choice, error routing and host visibility stable in fresh sessions.
"""

from pathlib import Path
from xml.etree import ElementTree as ET

import pytest
from click.testing import CliRunner

from scjson.cli import main
from scjson.context import DocumentContext, ExecutionMode, HOST_PROCESSOR, SCXML_PROCESSOR
from scjson.events import Event, HostSend, InternalEvent
from scjson.SCXMLDocumentHandler import SCXMLDocumentHandler


@pytest.fixture(params=[False, True], ids=["default", "reject"])
def reject(request, monkeypatch):
    """Select the public switch before context construction and initial entry."""
    key = "SCJSON_REJECT_UNSUPPORTED_SEND_TYPES"
    if request.param:
        monkeypatch.setenv(key, "1")
    else:
        monkeypatch.delenv(key, raising=False)
    return request.param


def _start(actions: str) -> DocumentContext:
    source = f"""<scxml xmlns="http://www.w3.org/2005/07/scxml" version="1.0"
            initial="s" datamodel="ecmascript">
        <state id="s"><onentry>{actions}</onentry></state></scxml>"""
    return DocumentContext.from_xml_string(source)


@pytest.mark.parametrize(("selector", "route"), [
    ("", "ordinary"),
    ('type="scxml"', "ordinary"),
    (f'type="{SCXML_PROCESSOR}"', "ordinary"),
    ('type="x-host"', "host"),
    (f'type="{HOST_PROCESSOR}"', "host"),
    ("typeexpr=\"'x-host'\"", "host"),
    ('type="urn:other"', "fallback"),
    ("typeexpr=\"'urn:other'\"", "fallback"),
    ('typeexpr="missing + 1"', "fallback"),
    ('targetexpr="missing + 1"', "error"),
    ('type="x-host" target="#_internal"', "error"),
    ("type=\"x-host\" targetexpr=\"'#_internal'\"", "error"),
])
def test_send_selection_before_first_step(reject, selector, route):
    """Check the actual destination and the exact error pair before consumption."""
    ctx = _start(f'<send event="ping" id="token" {selector}/>')
    assert ctx.reject_unsupported_send_types is reject
    assert ctx.model_dump(include={"reject_unsupported_send_types"}) == {
        "reject_unsupported_send_types": reject
    }
    outbox = ctx.take_host_outbox()
    queued = list(iter(ctx.events.pop, None))
    if route == "host":
        assert queued == []
        assert outbox == [HostSend(name="ping", send_id="token")]
    elif route == "error" or (route == "fallback" and reject):
        assert outbox == []
        assert queued == [InternalEvent(name="error.execution"), Event(name="error")]
    else:
        assert outbox == []
        assert queued == [Event(
            name="ping", send_id="token", origintype=SCXML_PROCESSOR,
            origin="#_scxml_" + ctx._scope_env(ctx.root_activation)["_sessionid"]
        )]
    assert ctx.take_host_outbox() == []


def test_host_registry_and_scheduled_delivery(reject):
    """The URI is visible with a null location. Only the API delivers host sends."""
    ctx = _start("""
        <send type="x-host" id="drop" event="canceled" delay="10s"/>
        <cancel sendid="drop"/>
        <send type="x-host" id="keep" event="delivered" delay="10s">
          <param name="n" expr="42"/>
        </send>
    """)
    env = ctx._scope_env(ctx.root_activation)
    expected = {
        "http://www.w3.org/TR/scxml/#SCXMLEventProcessor": {"location": "#_scxml_" + env["_sessionid"]},
        "https://softoboros.com/istate/host": {"location": None},
    }
    assert env["_ioprocessors"] == expected
    env["_ioprocessors"][HOST_PROCESSOR]["location"] = "attempted override"
    assert ctx._scope_env(ctx.root_activation)["_ioprocessors"] == expected
    ctx.advance_time(1)
    assert ctx.take_host_outbox() == []
    ctx.advance_time(10)
    assert not ctx.events
    assert ctx.take_host_outbox() == [HostSend(name="delivered", send_id="keep", data={"n": 42})]
    ctx.advance_time(10)
    assert ctx.take_host_outbox() == []
    assert not ctx.events


@pytest.mark.parametrize("number", [174, 326, 336])
@pytest.mark.parametrize("dialect", ["ecma", "python"])
@pytest.mark.parametrize("route", ["source", "reexport"])
@pytest.mark.parametrize("stepped", [False, True], ids=["wall", "stepped"])
def test_processor_charts(reject, number, dialect, route, stepped):
    """Compare the original and re-exported charts using the same XML loader."""
    charts = Path(__file__).resolve().parents[2] / "tutorial/Tests" / dialect / "W3C/Mandatory/Auto"
    if not charts.is_dir():
        pytest.skip("Alex Z tutorial submodule is unavailable")
    source = (charts / f"test{number}.scxml").read_text(encoding="utf-8-sig")
    if route == "reexport":
        handler = SCXMLDocumentHandler()
        source = handler.json_to_xml(handler.xml_to_json(source))
    ctx = DocumentContext.from_xml_string(source, execution_mode=ExecutionMode.LAX)
    assert ctx.reject_unsupported_send_types is reject
    if stepped:
        ctx.advance_time(0)
    ctx.run(steps=20)
    assert "pass" in ctx.configuration and "fail" not in ctx.configuration
    assert not ctx.events
    assert ctx.take_host_outbox() == []
    if number == 326:
        assert ctx.data_model["Var1"] == ctx.data_model["Var2"]
        assert ctx.data_model["Var1"][HOST_PROCESSOR]["location"] is None


def _processors(kind: str, attributes: str) -> str:
    if kind == "send":
        body = f'<s:onentry><s:send event="ping" {attributes}/></s:onentry>'
    else:
        body = f'<s:invoke id="child" {attributes}/>'
    return f'<s:scxml xmlns:s="http://www.w3.org/2005/07/scxml"><s:state id="a">{body}</s:state></s:scxml>'


@pytest.mark.parametrize("kind", ["send", "invoke"])
@pytest.mark.parametrize("literal", ["scxml", "x-host", "urn:vendor"])
def test_conflict_is_detected_only_on_strict_xml_intake(kind, literal, tmp_path):
    """Only authored XML can distinguish an explicit alias from a model default."""
    source = _processors(kind, f'type="{literal}" typeexpr="p"')
    path = tmp_path / "source.scxml"
    path.write_text(source, encoding="utf-8")
    strict = SCXMLDocumentHandler(strict_processor_types=True)
    message = f"SCXML <{kind}> cannot specify both type and typeexpr"
    with pytest.raises(ValueError, match=message):
        strict.xml_to_json(source)
    with pytest.raises(ValueError, match=message):
        strict.load(path)
    result = CliRunner().invoke(main, ["validate", str(path)])
    assert result.exit_code == 1 and message in result.output

    saved = SCXMLDocumentHandler().xml_to_json(source)
    exported = ET.fromstring(strict.json_to_xml(saved)).find(".//{*}" + kind)
    assert exported is not None and exported.get("typeexpr") == "p"
    assert exported.get("type") == (None if literal == "scxml" else literal)


@pytest.mark.parametrize("kind", ["send", "invoke"])
def test_expression_and_stored_default_validate(kind, tmp_path):
    """The XML source has no literal, although SCJSON supplies an alias."""
    handler = SCXMLDocumentHandler(strict_processor_types=True)
    source = _processors(kind, 'typeexpr="p"')
    saved = handler.xml_to_json(source)
    assert '"type_value": "scxml"' in saved
    for suffix, text in (("scxml", source), ("scjson", saved)):
        path = tmp_path / f"source.{suffix}"
        path.write_text(text, encoding="utf-8")
        result = CliRunner().invoke(main, ["validate", str(path)])
        assert result.exit_code == 0, result.output


def test_conflict_scope_honors_payload_and_embedded_chart_boundaries():
    """Opaque lookalikes are data. Embedded charts have their own typed sends."""
    strict = SCXMLDocumentHandler(strict_processor_types=True)
    source = """<scxml xmlns="http://www.w3.org/2005/07/scxml" xmlns:v="urn:vendor">
      <state id="s"><onentry>
        <v:send type="scxml" typeexpr="p"/>
        <send event="ok" v:type="other" typeexpr="p"><content>
          <v:packet><invoke type="scxml" typeexpr="p"/></v:packet>
        </content></send>
      </onentry></state></scxml>"""
    strict.xml_to_json(source)
    embedded = '<scxml><state><invoke><content>' + _processors("send", 'type="scxml" typeexpr="p"') + (
        "</content></invoke></state></scxml>"
    )
    with pytest.raises(ValueError, match="SCXML <send>"):
        strict.xml_to_json(embedded)
