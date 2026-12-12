"""
Agent Name: scjson-combined-release content model-path tests

Part of the scjson project.
Developed by Softoboros Technology Inc.
Licensed under the BSD 1-Clause License.

Verify that a ``<send>`` whose ``<content>`` has no body (``<content expr>``
or an empty ``<content/>``) loads and runs on the model path
(``DocumentContext.from_doc`` of a pydantic ``Scxml``) in executable blocks
of every shape, and that the model path gives the same result as the XML
path (ERRATA-029). The block shapes follow the punch list N6 condition:
blocks whose direct children are all one kind carry no
``execution_order``. The rows with a literal body or a ``<param>`` are
controls that already worked.
"""

import pytest

from scjson.context import DocumentContext
from scjson.events import Event
from scjson.pydantic import Scxml
from scjson.SCXMLDocumentHandler import SCXMLDocumentHandler

HEAD = ('<scxml xmlns="http://www.w3.org/2005/07/scxml" version="1.0" datamodel="ecmascript" initial="s">'
        '<datamodel><data id="n" expr="0"/><data id="got" expr="0"/></datamodel><state id="s">')
TAIL = ('<transition event="ping" target="t"><assign location="got" expr="_event.data"/></transition>'
        '</state><state id="t"/></scxml>')
S = '<send event="ping"><content expr="n + 1"/></send>'
E = '<send event="ping"><content/></send>'
HS = '<send type="x-host" event="o"><content expr="n + 1"/></send>'
S2 = '<send event="pong"/>'
R = '<raise event="r"/>'
A, L, SC = '<assign location="n" expr="n"/>', '<log expr="1"/>', '<script>1</script>'
C, F = '<cancel sendid="none"/>', '<foreach array="[]" item="i"/>'


def _if(body: str) -> str:
    """Wrap ``body`` in an ``<if>`` that is taken."""
    return f'<if cond="true">{body}</if>'


def _each(body: str) -> str:
    """Wrap ``body`` in a one-item ``<foreach>``."""
    return f'<foreach array="[1]" item="i">{body}</foreach>'


SHAPES = {
    "S": S, "S+send": S + S2, "S+send+send": S + S2 + S2,
    "if(S)": _if(S), "if(S+send)": _if(S + S2),
    "S+raise": S + R, "raise+S": R + S, "S+assign": S + A, "assign+S": A + S,
    "S+log": S + L, "S+script": S + SC, "S+cancel": S + C, "S+foreach": S + F,
    "S+raise+send": S + R + S2, "S+if(raise)": S + _if(R),
    "raise+if(S)": R + _if(S), "if(S+raise)": _if(S + R),
    "if(S,else,send)": _if(S + "<else/>" + S2), "if(S,else,raise)": _if(S + "<else/>" + R),
    "raise+if(S,else,send)": R + _if(S + "<else/>" + S2),
    "raise+if(raise,else,S)": R + _if(R + "<else/>" + S),
    "raise+if(S,elseif,raise)": R + _if(S + '<elseif cond="false"/>' + R),
    "raise+if(S+raise)": R + _if(S + R), "if(if(S+raise))": _if(_if(S + R)),
    "raise+if(raise+if(S))": R + _if(R + _if(S)),
    "raise+if(raise+if(S+raise))": R + _if(R + _if(S + R)),
    "raise+foreach(S)": R + _each(S), "raise+foreach(S+raise)": R + _each(S + R),
    "host S": HS, "host S+raise": HS + R, "host if(S)": _if(HS),
    "empty alone": E, "empty+raise": E + R, "if(empty)": _if(E),
    "host empty alone": '<send type="x-host" event="o"><content/></send>',
    "control: text alone": '<send event="ping"><content>hello</content></send>',
    "control: text+raise": '<send event="ping"><content>hello</content></send>' + R,
    "control: if(text)": _if('<send event="ping"><content>hello</content></send>'),
    "control: param alone": '<send event="ping"><param name="a" expr="n + 1"/></send>',
    "control: if(param)": _if('<send event="ping"><param name="a" expr="n + 1"/></send>'),
}


def _outcome(ctx: DocumentContext, where: str) -> dict:
    """Take ``go`` when the block is a transition, drain the queue, and summarize.

    @param ctx: A loaded context.
    @param where: ``"transition"`` or ``"onentry"``.
    @returns: Final configuration, data and host outbox.
    """
    if where == "transition":
        ctx.trace_step(Event(name="go"))
    for _ in range(20):
        if not ctx.events:
            break
        ctx.trace_step()
    return {
        "configuration": sorted(ctx.configuration),
        "n": ctx.data_model.get("n"),
        "got": ctx.data_model.get("got"),
        "outbox": [(event.name, event.data) for event in ctx.take_host_outbox()],
    }


@pytest.mark.parametrize("where", ["transition", "onentry"])
@pytest.mark.parametrize("shape", list(SHAPES))
def test_body_less_content_runs_alike_on_model_and_xml_paths(shape, where):
    """The model path runs every shape and matches the XML path."""
    body = SHAPES[shape]
    block = f'<transition event="go">{body}</transition>' if where == "transition" else f"<onentry>{body}</onentry>"
    xml = HEAD + block + TAIL
    expected = _outcome(DocumentContext.from_xml_string(xml), where)
    model = Scxml.model_validate_json(SCXMLDocumentHandler().xml_to_json(xml))
    assert _outcome(DocumentContext.from_doc(model), where) == expected
    if "host" not in shape and "else,S" not in shape:  # host sends leave; an else branch is not taken
        assert expected["configuration"] == ["__scxml_root__", "t"]
