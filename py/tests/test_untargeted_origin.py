"""
Agent Name: scjson-combined-release untargeted-origin tests

Part of the scjson project.
Developed by Softoboros Technology Inc.
Licensed under the BSD 1-Clause License.

Verify that an untargeted SCXML ``<send>`` carries this session's SCXML
processor location as ``_event.origin`` and the SCXML processor URI as
``_event.origintype`` (ERRATA-028). The negative controls check that
internal events, ``<raise>``, platform events and host sends stay without
an origin. The later tests pin an unsupported send type with the reject
switch off, a reply through both fields, and the invocation completion.
"""

from pydantic import PrivateAttr

from scjson.context import DocumentContext, HOST_PROCESSOR, SCXML_PROCESSOR
from scjson.events import Event

HEAD = '<scxml xmlns="http://www.w3.org/2005/07/scxml" datamodel="ecmascript" initial="s0">'


class ObservedContext(DocumentContext):
    """Record each event the interpreter takes for transition selection."""

    _observed: list[Event] = PrivateAttr(default_factory=list)

    def _execute_transitions(self, evt):
        if evt is not None:
            self._observed.append(evt)
        return super()._execute_transitions(evt)


def _run(chart: str) -> DocumentContext:
    """Load ``chart`` and process every queued event.

    @param chart: SCXML source text.
    @returns: The context after the queue is empty.
    """
    ctx = ObservedContext.from_xml_string(chart)
    for _ in range(50):
        if not ctx.events:
            break
        ctx.trace_step()
    return ctx


def _location(ctx: DocumentContext) -> str:
    """Return this session's SCXML processor location."""
    return "#_scxml_" + ctx._scope_env(ctx.root_activation)["_sessionid"]


def _observed(ctx: DocumentContext, name: str):
    """Return the first processed event called ``name``."""
    return next(evt for evt in ctx._observed if evt.name == name)


def test_untargeted_send_carries_this_sessions_origin():
    """An untargeted send, immediate or delayed, names this session as origin."""
    ctx = DocumentContext.from_xml_string(HEAD + """
      <state id="s0"><onentry>
        <send event="now"/>
        <send event="later" delay="1s"/>
      </onentry></state></scxml>""")
    event = ctx.events.pop()
    assert (event.name, event.origin) == ("now", _location(ctx))
    [(_, delayed)] = ctx.delayed_events
    assert (delayed.name, delayed.origin) == ("later", _location(ctx))


def test_untargeted_send_origintype_is_the_scxml_processor():
    """Origintype is the SCXML processor URI on the event and in ``_event``."""
    ctx = _run(HEAD + """
      <datamodel><data id="seen"/></datamodel>
      <state id="s0">
        <onentry><send event="foo"/></onentry>
        <transition event="foo" target="done"><assign location="seen" expr="_event.origintype"/></transition>
      </state><final id="done"/></scxml>""")
    assert _observed(ctx, "foo").origintype == SCXML_PROCESSOR
    assert ctx.data_model["seen"] == SCXML_PROCESSOR


def test_reply_to_the_origin_of_an_untargeted_send_reaches_this_session():
    """``targetexpr="_event.origin"`` sends back to the same session."""
    ctx = _run(HEAD + """
      <state id="s0">
        <onentry><send event="foo"/></onentry>
        <transition event="foo" target="s1"><send event="bar" targetexpr="_event.origin"/></transition>
        <transition event="*" target="fail"/>
      </state>
      <state id="s1">
        <transition event="bar" target="pass"/>
        <transition event="*" target="fail"/>
      </state>
      <final id="pass"/><final id="fail"/></scxml>""")
    assert "pass" in ctx.configuration
    assert not any(evt.name.startswith("error.") for evt in ctx._observed)
    assert _observed(ctx, "bar").origin == _location(ctx)


def test_negative_control_internal_and_platform_events_stay_without_origin():
    """Negative control: raise, #_internal, done.state and error events carry no origin."""
    ctx = _run(HEAD + """
      <datamodel><data id="seen" expr="'unset'"/></datamodel>
      <state id="s0" initial="inner">
        <onentry>
          <raise event="raised"/>
          <send event="internal" target="#_internal"/>
          <send event="bad" targetexpr="5"/>
        </onentry>
        <state id="inner"><transition target="end"/></state>
        <final id="end"/>
        <transition event="raised"><assign location="seen" expr="'origin' in _event || 'origintype' in _event"/></transition>
      </state></scxml>""")
    for name in ("raised", "internal", "error.execution", "done.state.s0"):
        event = _observed(ctx, name)
        assert (event.origin, event.origintype) == (None, None), name
    assert ctx.data_model["seen"] is False


def test_negative_control_host_send_gains_no_origin():
    """Negative control: a host send leaves through the outbox without origin."""
    ctx = DocumentContext.from_xml_string(HEAD + f"""
      <state id="s0"><onentry>
        <send event="out" type="{HOST_PROCESSOR}"/>
      </onentry></state></scxml>""")
    [sent] = ctx.take_host_outbox()
    assert (sent.name, sent.origin, sent.origintype) == ("out", None, None)
    assert not ctx.events


def test_untargeted_send_with_unsupported_type_and_reject_switch_off(monkeypatch):
    """With the reject switch off (the default) an unsupported type is still sent by this processor."""
    monkeypatch.delenv("SCJSON_REJECT_UNSUPPORTED_SEND_TYPES", raising=False)
    ctx = DocumentContext.from_xml_string(HEAD + """
      <state id="s0"><onentry>
        <send event="other" type="http://example.com/other"/>
      </onentry></state></scxml>""")
    assert ctx.reject_unsupported_send_types is False
    event = ctx.events.pop()
    assert (event.name, event.origin, event.origintype) == ("other", _location(ctx), SCXML_PROCESSOR)


def test_reply_through_origintype_and_origin_reaches_this_session():
    """``typeexpr="_event.origintype"`` with ``targetexpr="_event.origin"`` replies to this session."""
    ctx = _run(HEAD + """
      <state id="s0">
        <onentry><send event="foo"/></onentry>
        <transition event="foo" target="s1">
          <send event="bar" typeexpr="_event.origintype" targetexpr="_event.origin"/>
        </transition>
        <transition event="*" target="fail"/>
      </state>
      <state id="s1">
        <transition event="bar" target="pass"/>
        <transition event="*" target="fail"/>
      </state>
      <final id="pass"/><final id="fail"/></scxml>""")
    assert "pass" in ctx.configuration
    assert not any(evt.name.startswith("error.") for evt in ctx._observed)


def test_negative_control_invocation_completion_keeps_its_origin():
    """Negative control: ``done.invoke.<id>`` keeps the child location; ``done.invoke`` stays without origin.

    The child reports its own ``_sessionid`` in a message, so the expected
    location does not come from the origin stamping under test.
    """
    ctx = _run(HEAD + """
      <state id="s0">
        <invoke id="ch" type="scxml"><content>
          <scxml xmlns="http://www.w3.org/2005/07/scxml" datamodel="ecmascript" initial="c">
            <state id="c">
              <onentry><send event="hello" target="#_parent"><param name="sid" expr="_sessionid"/></send></onentry>
              <transition target="f"/>
            </state>
            <final id="f"/>
          </scxml>
        </content></invoke>
        <transition event="done.invoke.ch" target="pass"/>
      </state><final id="pass"/></scxml>""")
    assert "pass" in ctx.configuration
    child = "#_scxml_" + _observed(ctx, "hello").data["sid"]
    assert child != _location(ctx)
    completion = _observed(ctx, "done.invoke.ch")
    assert (completion.origin, completion.origintype, completion.invokeid) == (child, SCXML_PROCESSOR, "ch")
    alias = _observed(ctx, "done.invoke")
    assert (alias.origin, alias.origintype, alias.invokeid) == (None, None, "ch")
