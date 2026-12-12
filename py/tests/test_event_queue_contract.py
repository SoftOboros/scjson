"""
Agent Name: mls-combined-release queue-contract tests

Part of the scjson project.
Developed by Softoboros Technology Inc.
Licensed under the BSD 1-Clause License.

Pin the internal/external delivery contract merged from the held line
(ERRATA-020, held ERRATA-019) where the carried tests leave a gap, as found by
the independent check of merge steps 1 and 2 (finding F1):

- ``EventQueue.peek()`` looks at the internal queue first;
- ``<cancel>`` withdraws every delayed copy that carries the send id;
- a ``done.state`` completion of a compound state is an internal event;
- ``pop_state_completion()`` also takes a session completion;
- a session completion queues behind the session's earlier output.

End-to-end delivery of child output before ``done.invoke`` is not pinned here:
before merge step 3 the engine lets a queued ``done.invoke`` overtake the
event just taken from the queue (``DocumentContext.microstep``).
"""

from __future__ import annotations

from scjson.context import DocumentContext, ExecutionMode
from scjson.events import Event, EventQueue, InternalEvent, SessionCompletion, StateCompletion


def _load(xml: str) -> DocumentContext:
    """Load ``xml`` in lax mode and run it to quiescence.

    :param xml: SCXML source text.
    :returns: The started context.
    """
    ctx = DocumentContext.from_xml_string(xml, execution_mode=ExecutionMode.LAX)
    ctx.run()
    return ctx


def test_peek_returns_the_internal_head_before_an_earlier_external_event() -> None:
    """``peek`` agrees with ``pop``: an internal event outranks an earlier external one."""
    queue = EventQueue()
    queue.push(Event(name="external"))
    queue.push(InternalEvent(name="internal"))
    assert queue.peek().name == "internal"
    assert queue.pop().name == "internal"
    assert queue.peek().name == "external"


def test_cancel_withdraws_every_delayed_copy_with_the_send_id() -> None:
    """Two delayed sends sharing one id are both withdrawn; another id survives."""
    ctx = _load("""<scxml xmlns="http://www.w3.org/2005/07/scxml" version="1.0"
      datamodel="ecmascript" initial="s">
      <datamodel><data id="seen" expr="''"/></datamodel>
      <state id="s">
        <onentry>
          <send id="dup" event="a" delay="1s"/>
          <send id="dup" event="b" delay="2s"/>
          <send id="keep" event="k" delay="1s"/>
          <cancel sendid="dup"/>
        </onentry>
        <transition event="a"><assign location="seen" expr="seen + 'a'"/></transition>
        <transition event="b"><assign location="seen" expr="seen + 'b'"/></transition>
        <transition event="k"><assign location="seen" expr="seen + 'k'"/></transition>
      </state>
    </scxml>""")
    ctx.advance_time(3.0)
    ctx.run()
    assert ctx.data_model["seen"] == "k"


def test_compound_done_state_outranks_a_pending_external_event() -> None:
    """``done.state`` of a compound state is internal, so it precedes a queued external event."""
    ctx = _load("""<scxml xmlns="http://www.w3.org/2005/07/scxml" version="1.0"
      datamodel="ecmascript" initial="p">
      <state id="p" initial="a">
        <state id="a">
          <onentry><send event="ext"/></onentry>
          <transition target="f"/>
        </state>
        <final id="f"/>
        <transition event="done.state.p" target="pass"/>
        <transition event="ext" target="fail"/>
      </state>
      <final id="pass"/><final id="fail"/>
    </scxml>""")
    assert "pass" in ctx.configuration and "fail" not in ctx.configuration
    assert issubclass(StateCompletion, InternalEvent)


def test_pop_state_completion_takes_a_session_completion() -> None:
    """A session completion at the head is a state completion; an external event is not."""
    queue = EventQueue()
    queue.push(SessionCompletion(name="done.state.root"))
    queue.push(Event(name="external"))
    assert queue.pop_state_completion().name == "done.state.root"
    assert queue.pop_state_completion() is None
    assert queue.pop().name == "external"


def test_session_completion_queues_behind_earlier_output() -> None:
    """A top-level final queues its completion behind the session's earlier output.

    An invoker drains the child's queue in order (``ScxmlInvokeHandler._pump``)
    and reports ``done.invoke`` at the completion, so the completion must not
    outrank output the child queued before it.
    """
    ctx = DocumentContext.from_xml_string("""<scxml xmlns="http://www.w3.org/2005/07/scxml"
      version="1.0" datamodel="ecmascript" initial="c0">
      <state id="c0">
        <onentry><send event="out"/></onentry>
        <transition target="cf"/>
      </state>
      <final id="cf"/>
    </scxml>""", execution_mode=ExecutionMode.LAX)
    root = ctx.root_activation.id
    first, second = ctx.events.pop(), ctx.events.pop()
    assert (first.name, second.name) == ("out", f"done.state.{root}")
    assert isinstance(second, SessionCompletion) and not isinstance(second, InternalEvent)
