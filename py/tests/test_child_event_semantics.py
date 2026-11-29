"""Verify original Alex Z scripts, finalization, and addressed child replies.

Agent Name: python-child-event-semantics

Part of the scjson project.
Developed by Softoboros Technology Inc.
Licensed under the BSD 1-Clause License.
"""

from pathlib import Path

from pydantic import PrivateAttr
import pytest

from scjson.context import DocumentContext, SCXML_PROCESSOR
from scjson.events import Event
from scjson.SCXMLDocumentHandler import SCXMLDocumentHandler


CORPUS = Path(__file__).resolve().parents[2] / "tutorial/Tests/ecma"
AUTO = Path("W3C/Mandatory/Auto")
ORIGIN = Path("Custom/invoke/testInvokeEventOrigin.scxml")


class ObservedContext(DocumentContext):
    """Record actual dispatches on a clock that starts at zero."""

    _use_wall_clock: bool = PrivateAttr(default=False)
    _timer_now: float = PrivateAttr(default=0.0)
    _observed: list[Event] = PrivateAttr(default_factory=list)

    def _execute_transitions(self, evt):
        if evt is not None:
            self._observed.append(evt)
        return super()._execute_transitions(evt)


def load(path, loader, tmp_path, order="strict"):
    """Open original XML, saved SCJSON, or the direct SCXML export."""
    if loader == "xml":
        return ObservedContext.from_xml_file(path, ordering_mode=order)
    handler = SCXMLDocumentHandler()
    saved = tmp_path / "fixture.scjson"
    saved.write_text(handler.xml_to_json(path.read_text(encoding="utf-8-sig")), encoding="utf-8")
    if loader == "roundtrip":
        exported = tmp_path / "roundtrip.scxml"
        exported.write_text(handler.json_to_xml(saved.read_text(encoding="utf-8")), encoding="utf-8")
        return ObservedContext.from_xml_file(exported, ordering_mode=order)
    return ObservedContext.from_json_file(saved, ordering_mode=order)


def original(relative):
    """Find an authored tutorial chart in the initialized submodule."""
    path = CORPUS / relative
    if not path.is_file():
        pytest.skip("Initialize the tutorial submodule to run the original chart")
    return path


@pytest.mark.parametrize("loader", ["xml", "scjson", "roundtrip"])
@pytest.mark.parametrize("relative", [AUTO / "test303.scxml", AUTO / "test233.scxml", ORIGIN])
def test_original(loader, relative, tmp_path):
    """Verify the authored verdict and events on original, saved, and exported bytes."""
    ctx = load(original(relative), loader, tmp_path)
    while ctx.events:
        ctx.trace_step()
    assert ctx.leaf_state_ids() & ctx.configuration == {"pass"}
    assert all(not evt.name.startswith("error.") for evt in ctx._observed)
    if relative.name == "test303.scxml":
        assert ctx.data_model["Var1"] == 1
    elif relative.name == "test233.scxml":
        evt = next(evt for evt in ctx._observed if evt.name == "childToParent")
        assert evt.invokeid and evt.data == {"aParam": 2}
        assert ctx.data_model["Var1"] == 2
    else:
        evt = next(evt for evt in ctx._observed if evt.name == "register")
        assert evt.invokeid == "ID_SUB"
        assert evt.origin.startswith("#_scxml_") and evt.origintype == SCXML_PROCESSOR
        assert "done.invoke.ID_SUB" in [evt.name for evt in ctx._observed]
        assert not ctx.delayed_events


@pytest.mark.parametrize("loader", ["xml", "scjson"])
@pytest.mark.parametrize("cancel", [False, True])
def test_addressed_reply_at_deadline(loader, cancel, tmp_path):
    """Dispatch or cancel a delayed reply addressed to the actual child session."""
    text = original(ORIGIN).read_text(encoding="utf-8-sig")
    old = '<send event="parent.confirm" targetexpr="_event.origin"/>'
    assert text.count(old) == 1
    new = '<send event="parent.confirm" targetexpr="_event.origin" id="reply" delay="100ms"/>'
    if cancel:
        new += '<cancel sendid="reply"/>'
    path = tmp_path / "delayed-reply.scxml"
    path.write_text(text.replace(old, new), encoding="utf-8")
    ctx = load(path, loader, tmp_path)
    ctx.run()
    ctx.advance_time(0.099)
    ctx.run()
    assert "s1" in ctx.configuration
    ctx.advance_time(0.001)
    ctx.run()
    assert ("pass" in ctx.configuration) is (not cancel)
    if cancel:
        ctx.advance_time(0.9)
        ctx.run()
        assert "fail" in ctx.configuration


@pytest.mark.parametrize("loader", ["xml", "scjson"])
@pytest.mark.parametrize(("expr", "error"), [
    ("missing", "error.execution"),
    ("'#_scxml_missing'", "error.communication"),
])
def test_reply_error_does_not_loop_back(loader, expr, error, tmp_path):
    """Distinguish invalid target expressions from unknown session locations."""
    path = tmp_path / "invalid-reply.scxml"
    path.write_text(f'''<scxml xmlns="http://www.w3.org/2005/07/scxml" version="1.0" initial="s">
      <state id="s"><onentry><send event="reply" targetexpr="{expr}"/></onentry>
        <transition event="{error}" target="pass"/>
        <transition event="reply" target="fail"/>
      </state><final id="pass"/><final id="fail"/>
    </scxml>''', encoding="utf-8")
    ctx = load(path, loader, tmp_path)
    ctx.run()
    assert ctx.leaf_state_ids() & ctx.configuration == {"pass"}
    assert not any(evt.name == "reply" for evt in ctx._observed)


@pytest.mark.parametrize("loader", ["xml", "scjson"])
@pytest.mark.parametrize("mode", ["strict", "scion", "tolerant"])
def test_finalize_uses_real_events_in_order_and_only_once(loader, mode, tmp_path):
    """Fold two child messages then completion without running on the alias."""
    path = tmp_path / "messages.scxml"
    path.write_text('''<scxml xmlns="http://www.w3.org/2005/07/scxml" version="1.0"
      datamodel="ecmascript" initial="s">
      <datamodel><data id="value" expr="0"/></datamodel>
      <state id="s">
        <invoke id="child"><content>
          <scxml version="1.0" datamodel="ecmascript" initial="fin">
            <final id="fin">
              <onentry>
                <send event="message" target="#_parent"><param name="n" expr="1"/></send>
                <send event="message" target="#_parent"><param name="n" expr="2"/></send>
              </onentry>
              <donedata><param name="n" expr="3"/></donedata>
            </final>
          </scxml>
        </content><finalize><assign location="value" expr="value * 10 + _event.data.n"/></finalize></invoke>
        <transition event="message" cond="value == 1 || value == 12"/>
        <transition event="message" target="fail"/>
        <transition event="done.invoke.child" cond="value == 123"/>
        <transition event="done.invoke" cond="value == 123" target="pass"/>
      </state><final id="fail"/><final id="pass"/>
    </scxml>''', encoding="utf-8")
    ctx = load(path, loader, tmp_path, mode)
    ctx.run()
    assert ctx.leaf_state_ids() & ctx.configuration == {"pass"}
    assert ctx.data_model["value"] == 123
    assert [evt.name for evt in ctx._observed if not evt.name.startswith("done.state.")] == [
        "message", "message", "done.invoke.child", "done.invoke",
    ]


@pytest.mark.parametrize("loader", ["xml", "scjson"])
def test_live_cancel_discards_pending_output_and_keeps_legacy_hook(loader, tmp_path):
    """Skip live cancellation finalization and preserve the unavailable-child hook."""
    path = tmp_path / "cancel.scxml"
    path.write_text('''<scxml xmlns="http://www.w3.org/2005/07/scxml" version="1.0"
      datamodel="ecmascript" initial="s">
      <datamodel><data id="value" expr="0"/></datamodel>
      <state id="s">
        <invoke id="live"><content>
          <scxml version="1.0" initial="ready"><state id="ready"><onentry>
            <send event="childReady" target="#_parent"/>
          </onentry></state></scxml>
        </content><finalize><assign location="value" expr="1"/></finalize></invoke>
        <invoke id="unavailable"><finalize><assign location="value" expr="value + 10"/></finalize></invoke>
        <transition event="stop" target="pass"/>
      </state><state id="pass"><transition event="childReady" target="fail"/></state><final id="fail"/>
    </scxml>''', encoding="utf-8")
    ctx = load(path, loader, tmp_path)
    ctx.trace_step(Event(name="stop"))
    ctx.run()
    assert ctx.leaf_state_ids() & ctx.configuration == {"pass"}
    assert ctx.data_model["value"] == 10


def test_var_initializer_keeps_dialect_boundary(tmp_path):
    """An initialized var cannot create an undeclared script variable."""
    path = tmp_path / "script.scxml"
    path.write_text('''<scxml xmlns="http://www.w3.org/2005/07/scxml" version="1.0"
      datamodel="ecmascript" initial="s">
      <state id="s"><onentry><script>var missing = 1</script></onentry>
        <transition event="error.execution" target="pass"/>
      </state><final id="pass"/>
    </scxml>''', encoding="utf-8")
    ctx = load(path, "xml", tmp_path)
    ctx.run()
    assert ctx.leaf_state_ids() & ctx.configuration == {"pass"}
    assert "missing" not in ctx.data_model
