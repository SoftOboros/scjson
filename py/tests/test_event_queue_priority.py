"""Exercise internal event priority and cancellation across ready and delayed sends.

Agent Name: python-event-queue-priority

Part of the scjson project.
Developed by Softoboros Technology Inc.
Licensed under the BSD 1-Clause License.
"""

from pathlib import Path
from xml.etree import ElementTree

from pydantic import PrivateAttr
import pytest

from scjson.context import DocumentContext
from scjson.events import Event, EventQueue, InternalEvent
from scjson.SCXMLDocumentHandler import SCXMLDocumentHandler


class LogicalClock(DocumentContext):
    """Start every timer at logical time zero, including initial entry sends."""

    _use_wall_clock: bool = PrivateAttr(default=False)
    _timer_now: float = PrivateAttr(default=0.0)


def load(path, route, tmp_path):
    """Open an authored XML file or its independently saved SCJSON conversion."""
    if route == "xml":
        return LogicalClock.from_xml_file(path)
    saved = tmp_path / "document.scjson"
    saved.write_text(SCXMLDocumentHandler().xml_to_json(path.read_text(encoding="utf-8")), encoding="utf-8")
    return LogicalClock.from_json_file(saved)


@pytest.mark.parametrize("dialect", ["ecma", "python"])
@pytest.mark.parametrize("route", ["xml", "scjson"])
@pytest.mark.parametrize("keep_raise", [True, False], ids=["authored", "no_raise"])
def test_original_423_priority(dialect, route, keep_raise, tmp_path):
    """Deliver the raise before the ready external event in the original and remove only that raise."""
    path = Path(__file__).resolve().parents[2] / f"tutorial/Tests/{dialect}/W3C/Mandatory/Auto/test423.scxml"
    if not path.exists():
        pytest.skip("Alex Z tutorial submodule is unavailable")
    if not keep_raise:
        chart = ElementTree.parse(path)
        block = chart.find(".//{*}onentry")
        block.remove(block.find("{*}raise"))
        path = tmp_path / "no-raise.scxml"
        chart.write(path, encoding="utf-8", xml_declaration=True)
    ctx = load(path, route, tmp_path)
    delivered = []
    while ctx.events:
        delivered.append(ctx.trace_step()["event"]["name"])
    if keep_raise:
        assert delivered == ["internalEvent", "externalEvent1"]
    else:
        assert delivered[0] == "externalEvent1"
    before = "s1" if keep_raise else "fail"
    assert ctx.leaf_state_ids() & ctx.configuration == {before}
    assert [(deadline, event.name) for deadline, event in ctx.delayed_events] == [(1.0, "externalEvent2")]
    ctx.advance_time(0.999)
    assert ctx.events.peek() is None
    ctx.advance_time(0.001)
    assert ctx.events.peek().name == "externalEvent2"
    ctx.run()
    assert ctx.leaf_state_ids() & ctx.configuration == {"pass" if keep_raise else "fail"}


@pytest.mark.parametrize("route", ["xml", "scjson"])
def test_explicit_internal_send_retains_its_class_when_released(route, tmp_path):
    """Place due internal sends after an earlier raise and before both ready external sends."""
    path = tmp_path / "priority.scxml"
    path.write_text('''<scxml xmlns="http://www.w3.org/2005/07/scxml" version="1.0">
      <state id="s"><onentry>
        <send event="ready"/><send event="later" delay="1s"/>
        <send event="internalNow" target="#_internal"/>
        <send event="internalLater" target="#_internal" delay="1s"/>
        <raise event="raised"/>
      </onentry></state></scxml>''', encoding="utf-8")
    ctx = load(path, route, tmp_path)
    ctx.advance_time(1.0)
    assert [event.name for event in iter(ctx.events.pop, None)] == [
        "internalNow", "raised", "internalLater", "ready", "later",
    ]


@pytest.mark.parametrize("route", ["xml", "scjson"])
def test_repeat_one_send_then_cancel_ready_and_delayed_copies(route, tmp_path):
    """Execute one authored send twice, then cancel both copies by its static ID."""
    path = tmp_path / "cancel.scxml"
    path.write_text('''<scxml xmlns="http://www.w3.org/2005/07/scxml" version="1.0">
      <state id="s"><onentry><send id="one" event="drop" delay="1s"/></onentry>
        <transition event="again" target="s"/>
        <transition event="stop"><cancel sendid="one"/></transition>
      </state></scxml>''', encoding="utf-8")
    ctx = load(path, route, tmp_path)
    ctx.advance_time(0.5)
    ctx.trace_step(Event(name="again"))
    ctx.advance_time(0.5)
    assert ctx.events.peek().name == "drop"
    assert [event.name for _, event in ctx.delayed_events] == ["drop"]
    ctx.enqueue("survivor")
    ctx.trace_step(Event(name="stop"))
    assert not ctx.delayed_events
    assert [event.name for event in iter(ctx.events.pop, None)] == ["survivor"]


def test_queue_front_fifo_and_cancel_all_matching_classes():
    """Retain normal external FIFO and explicit prepend behavior within each delivery class."""
    queue = EventQueue()
    for e in [Event(name="e1"), InternalEvent(name="i1"), Event(name="remove", send_id="x"),
              InternalEvent(name="remove", send_id="x"), InternalEvent(name="i2"), Event(name="e2")]:
        queue.push(e)
    queue.push_front(Event(name="external-front"))
    queue.push_front(InternalEvent(name="internal-front"))
    assert queue.cancel("x") and not queue.cancel("x")
    assert [e.name for e in iter(queue.pop, None)] == ["internal-front", "i1", "i2", "external-front", "e1", "e2"]
