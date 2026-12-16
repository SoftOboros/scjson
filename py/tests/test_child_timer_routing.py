"""Keep invoked-session timers local and compatibility completion ordered.

Agent Name: python-child-timer-routing

Part of the scjson project.
Developed by Softoboros Technology Inc.
Licensed under the BSD 1-Clause License.
"""

import pytest

from scjson.context import DocumentContext, SCXML_PROCESSOR
from scjson.events import InvocationEvent


def _parent(actions, edges, transitions, forwarding=""):
    return DocumentContext.from_xml_string(f"""
      <scxml xmlns="http://www.w3.org/2005/07/scxml" version="1.0" initial="parent">
        <state id="parent">
          <invoke id="peer" type="scxml" {forwarding}><content>
            <scxml version="1.0" initial="waiting">
              <state id="waiting">
                <onentry>{actions}</onentry>
                {edges}
              </state>
              <final id="finished"/>
            </scxml>
          </content></invoke>
          {transitions}
        </state>
        <final id="pass"/><final id="fail"/>
      </scxml>""")


@pytest.mark.parametrize("step", ["microstep", "trace_step"])
@pytest.mark.parametrize("target", ["", 'target="#_internal"'])
def test_watchdog_belongs_to_child(step, target):
    """An invoked watchdog takes its own edge and reports only output and completion."""
    parent = _parent(
        f'<send event="tick" delay="500ms" {target}/>',
        '<transition event="tick" target="finished"><send event="reply" target="#_parent"/></transition>',
        '<transition event="tick" target="fail"/><transition event="done.invoke" target="pass"/>',
    )
    child = parent.invocations["peer"].child
    parent.advance_time(0.375)
    assert "waiting" in child.configuration and not parent.events
    parent.advance_time(0.125)
    assert "finished" in child.configuration
    reply, completion = parent.events._q
    assert [reply.name, completion.name] == ["reply", "done.invoke.peer"]
    for event in (reply, completion):
        assert isinstance(event, InvocationEvent)
        assert event.invokeid == "peer"
        assert event.origin == f"#_scxml_{child._session_id}"
        assert event.origintype == SCXML_PROCESSOR
    getattr(parent, step)()
    assert "parent" in parent.configuration
    getattr(parent, step)()
    assert "pass" in parent.configuration
    alias = parent.events.peek()
    assert alias.name == "done.invoke" and not alias.run_finalize
    assert alias.invokeid == "peer" and alias.origin is None and alias.origintype is None


def test_addressed_reply_and_completion_share_one_ordered_queue():
    """The generic alias follows dispatch of the qualified event, ahead of later traffic."""
    parent = _parent(
        '<send event="ready" target="#_parent"/>',
        '<transition event="request" target="finished"><send event="reply" target="#_parent"/></transition>',
        '<transition event="ready"><send event="request" target="#_peer"/></transition>'
        '<transition event="done.invoke.peer"/><transition event="done.invoke" target="pass"/>',
    )
    parent.trace_step()
    assert [e.name for e in parent.events._q] == ["reply", "done.invoke.peer"]
    parent.enqueue("later")
    parent.trace_step()
    parent.trace_step()
    assert [e.name for e in parent.events._q] == ["done.invoke", "later"]
    parent.trace_step()
    assert "pass" in parent.configuration


@pytest.mark.parametrize("cancel", [False, True])
def test_local_and_parent_deliveries_keep_separate_routes(cancel):
    """A child can cancel its local timer without suppressing an explicit parent send."""
    parent = _parent(
        '<send id="local" event="tick" delay="250ms"/>'
        '<send id="out" event="notice" delay="500ms" target="#_parent"/>'
        + ('<cancel sendid="local"/>' if cancel else ''),
        '<transition event="tick"><send event="observed" target="#_parent"/></transition>',
        '<transition event="tick" target="fail"/>',
    )
    parent.advance_time(0.250)
    assert [e.name for e in parent.events._q] == ([] if cancel else ["observed"])
    parent.advance_time(0.250)
    assert [e.name for e in parent.events._q] == (["notice"] if cancel else ["observed", "notice"])


@pytest.mark.parametrize("step", ["microstep", "trace_step"])
@pytest.mark.parametrize("forwarding", ["", 'autoforward="false"'])
def test_notice_does_not_return_to_a_child_waiting_for_its_timer(step, forwarding):
    """An opted-out invoked session receives its own timer, not its startup notice."""
    parent = _parent(
        '<send event="tick" id="clock" delay="500ms"/><send event="ready" target="#_parent"/>',
        '<transition event="tick" target="finished"><send event="result" target="#_parent"/></transition>'
        '<transition event="*" target="finished"><send event="early" target="#_parent"/></transition>',
        '<transition event="ready"><cancel sendid="clock"/></transition>'
        '<transition event="result" target="pass"/><transition event="early" target="fail"/>',
        forwarding,
    )
    child = parent.invocations["peer"].child
    getattr(parent, step)()
    assert "waiting" in child.configuration and not parent.events
    parent.advance_time(0.5)
    assert [e.name for e in parent.events._q] == ["result", "done.invoke.peer"]
    getattr(parent, step)()
    assert "pass" in parent.configuration


@pytest.mark.parametrize("step", ["microstep", "trace_step"])
def test_enabled_autoforward_reaches_the_child_once(step):
    """An opted-in real child receives its notice before the parent handles the reply."""
    parent = _parent(
        '<send event="ready" target="#_parent"/>',
        '<transition event="ready" target="finished"><send event="received" target="#_parent"/></transition>',
        '<transition event="received" target="pass"/>',
        'autoforward="true"',
    )
    child = parent.invocations["peer"].child
    getattr(parent, step)()
    assert "finished" in child.configuration
    assert [e.name for e in parent.events._q] == ["received", "done.invoke.peer"]
    getattr(parent, step)()
    assert "pass" in parent.configuration


@pytest.mark.parametrize("step", ["microstep", "trace_step"])
def test_compatibility_alias_stays_in_the_parent(step):
    """A sibling sees ordinary external traffic but no synthetic completion alias."""
    parent = DocumentContext.from_xml_string("""
      <scxml xmlns="http://www.w3.org/2005/07/scxml" version="1.0" initial="parent">
        <state id="parent">
          <invoke id="worker"><content><scxml version="1.0" initial="busy">
            <state id="busy"><onentry><send event="done" delay="250ms"/></onentry>
              <transition event="done" target="finished"/></state>
            <final id="finished"/>
          </scxml></content></invoke>
          <invoke id="observer" autoforward="true"><content><scxml version="1.0" initial="watch">
            <state id="watch"><transition event="done.invoke">
              <send event="seen" target="#_parent"/>
            </transition></state>
          </scxml></content></invoke>
        </state>
      </scxml>""")
    parent.advance_time(0.25)
    assert [e.name for e in parent.events._q] == ["done.invoke.worker"]
    getattr(parent, step)()
    assert [e.name for e in parent.events._q] == ["done.invoke"]
    getattr(parent, step)()
    assert not parent.events
    # An application event with the same name is still eligible for forwarding.
    parent.enqueue("done.invoke")
    getattr(parent, step)()
    assert [e.name for e in parent.events._q] == ["seen"]
