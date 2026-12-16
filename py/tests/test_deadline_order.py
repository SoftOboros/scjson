"""
Agent Name: Python deadline regression checks

Part of the scjson project.
Developed by Softoboros Technology Inc.
Licensed under the BSD 1-Clause License.

Check cancellation, queue ownership and ordered mock time.
"""

import pytest

from scjson.context import DocumentContext


def _race(parent="1s", child="2s"):
    return DocumentContext.from_xml_string(f"""
    <scxml xmlns="http://www.w3.org/2005/07/scxml" version="1.0" initial="active">
      <state id="active">
        <onentry><send event="leave" delay="{parent}"/></onentry>
        <invoke id="worker"><content><scxml version="1.0" initial="working">
          <state id="working">
            <onentry><send event="finish" delay="{child}"/></onentry>
            <transition event="finish" target="done"/>
          </state>
          <final id="done"/>
        </scxml></content></invoke>
        <transition event="leave" target="waiting"/>
        <transition event="done.invoke.worker" target="childFirst"/>
      </state>
      <state id="waiting">
        <onentry><send event="check" delay="2s"/></onentry>
        <transition event="done.invoke.worker" target="late"/>
        <transition event="check" target="pass"/>
      </state>
      <final id="childFirst"/><final id="late"/><final id="pass"/>
    </scxml>""")


@pytest.mark.parametrize("intervals", [(3,), (1, 2), (0.5, 1.5, 1)])
def test_earlier_exit_cancels_invocation(intervals):
    """W3C 237 must schedule the second timeout at the first deadline."""
    ctx = _race()
    worker = ctx.invocations["worker"]
    for seconds in intervals:
        ctx.run_for(seconds)
    assert "pass" in ctx.configuration and worker.child is None


def test_release_then_ordered_run():
    """Keep the endpoint queued for inspection and settle it before moving on."""
    ctx = _race()
    ctx.advance_time(1)
    assert ctx.events.peek().name == "leave" and "active" in ctx.configuration
    ctx.run_for(2)
    assert "pass" in ctx.configuration


def test_earlier_child_completes():
    """An earlier child deadline must reach the parent before its watchdog."""
    ctx = _race("2s", "1s")
    ctx.run_for(3)
    assert "childFirst" in ctx.configuration


def test_simultaneous_deadlines():
    """The parent leaves first, but cannot cancel an already queued completion."""
    ctx = _race("1s", "1s")
    ctx.run_for(3)
    assert "late" in ctx.configuration


def test_budget_is_shared():
    """Stopping after one dispatch leaves the second timeout in the future."""
    ctx = _race()
    ctx.run_for(3, steps=1)
    assert "waiting" in ctx.configuration and ctx._next_timer_delay() == 2
    ctx.run_for(2)
    assert "pass" in ctx.configuration


@pytest.mark.parametrize("bad", [-1, float("nan"), float("inf")])
def test_invalid_interval(bad):
    """Reject invalid intervals before moving any clock."""
    ctx = _race()
    with pytest.raises(ValueError):
        ctx.run_for(bad)
    assert ctx._next_timer_delay() == 1
