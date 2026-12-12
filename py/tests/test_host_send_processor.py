"""
Agent Name: mls-combined-release host-send tests

Part of the scjson project.
Developed by Softoboros Technology Inc.
Licensed under the BSD 1-Clause License.

Verify the host Event I/O Processor EXTENSION in the Python engine.

A ``<send>`` whose type is the host processor (``x-host`` or
``https://softoboros.com/istate/host``) leaves the session: it never reaches
the session's own queue, and the host reads it with
``DocumentContext.take_host_outbox()``. The tests below cover delay, id,
``idlocation``, ``<cancel>``, ``<param>``, ``namelist``, ``<content>``, a
target giving ``error.execution``, and the outbox's order and clearing.

Tests whose names end in ``_negative_control`` assert that something does not
change for sends that are not host sends. They pass on an engine without the
processor's routing and are not counted as coverage of it.

Tests marked "pins a prototype choice" record behavior that the punch list
(M3, M4; questions Q2, Q3) leaves open for the owner. They hold the prototype's
behavior in place until that decision, and change with it.
"""

from __future__ import annotations

import pytest

from scjson.context import (
    HOST_PROCESSOR,
    REJECT_UNSUPPORTED_SEND_TYPES_ENV,
    SCXML_PROCESSOR,
    DocumentContext,
    ExecutionMode,
    _system_variables,
)
from scjson.events import HostSend

HOST_TYPES = ["x-host", HOST_PROCESSOR]


def _chart(onentry: str, datamodel: str = "") -> str:
    """Build a chart whose ``s0`` runs ``onentry`` and would consume ``ping``.

    :param onentry: Executable content placed in ``s0``'s ``<onentry>``.
    :param datamodel: Optional ``<data>`` elements for the root datamodel.
    :returns: SCXML source text.
    """
    return f"""<scxml xmlns="http://www.w3.org/2005/07/scxml" version="1.0"
      datamodel="ecmascript" initial="s0">
      <datamodel>{datamodel}</datamodel>
      <state id="s0">
        <onentry>{onentry}</onentry>
        <transition event="ping" target="looped"/>
        <transition event="error.execution" target="err_exec"/>
        <transition event="error.communication" target="err_comm"/>
      </state>
      <state id="looped"/><state id="err_exec"/><state id="err_comm"/>
    </scxml>"""


def _start(onentry: str, datamodel: str = "") -> DocumentContext:
    """Load ``_chart(onentry)`` and run it to quiescence.

    :param onentry: Executable content for ``s0``'s ``<onentry>``.
    :param datamodel: Optional ``<data>`` elements.
    :returns: The started context.
    """
    ctx = DocumentContext.from_xml_string(_chart(onentry, datamodel), execution_mode=ExecutionMode.LAX)
    ctx.run()
    return ctx


def _leaf(ctx: DocumentContext) -> set[str]:
    """Return the active atomic states of ``ctx``."""
    return set(ctx.configuration) & {"s0", "looped", "err_exec", "err_comm"}


def _summary(events: list) -> list[tuple]:
    """Reduce outbox entries to ``(name, data, send_id)`` tuples."""
    return [(e.name, e.data, e.send_id) for e in events]


@pytest.mark.parametrize("send_type", HOST_TYPES)
def test_untargeted_host_send_leaves_the_session(send_type: str) -> None:
    """A host send reaches the outbox and never the session's own queue."""
    ctx = _start(f'<send type="{send_type}" event="ping"/>')
    assert _leaf(ctx) == {"s0"}
    taken = ctx.take_host_outbox()
    assert _summary(taken) == [("ping", None, None)]
    assert all(isinstance(e, HostSend) for e in taken)
    assert not ctx.events


def test_delay_holds_host_send_until_the_timer_fires() -> None:
    """``delay`` is honored: nothing before the timer, the message after it."""
    ctx = _start('<send type="x-host" event="ping" delay="500ms"/>')
    assert ctx.take_host_outbox() == []
    ctx.advance_time(0.4)
    ctx.run()
    assert ctx.take_host_outbox() == []
    ctx.advance_time(0.2)
    ctx.run()
    assert _summary(ctx.take_host_outbox()) == [("ping", None, None)]
    assert _leaf(ctx) == {"s0"}


def test_delayexpr_is_honored_for_host_send() -> None:
    """``delayexpr`` is evaluated the same way as for an SCXML send."""
    ctx = _start('<send type="x-host" event="ping" delayexpr="d"/>', '<data id="d" expr="\'1s\'"/>')
    assert ctx.take_host_outbox() == []
    ctx.advance_time(1.0)
    ctx.run()
    assert [e.name for e in ctx.take_host_outbox()] == ["ping"]


def test_id_is_carried_on_the_outbox_entry() -> None:
    """An authored ``id`` is the entry's ``send_id``."""
    ctx = _start('<send type="x-host" event="ping" id="h1"/>')
    assert _summary(ctx.take_host_outbox()) == [("ping", None, "h1")]


def test_idlocation_is_assigned_and_matches_the_entry() -> None:
    """``idlocation`` receives a generated id that the entry also carries."""
    ctx = _start('<send type="x-host" event="ping" idlocation="hid"/>', '<data id="hid"/>')
    (entry,) = ctx.take_host_outbox()
    assert isinstance(ctx.data_model["hid"], str) and ctx.data_model["hid"]
    assert entry.send_id == ctx.data_model["hid"]


def test_cancel_withdraws_a_delayed_host_send_negative_control() -> None:
    """Negative control: a cancelled delayed host send never reaches the outbox.

    It asserts an absence, so it also passes with the host routing switched
    off; ``test_cancel_withdraws_only_the_named_host_send`` is the coverage.
    """
    ctx = _start('<send type="x-host" event="ping" delay="500ms" id="h1"/><cancel sendid="h1"/>')
    ctx.advance_time(1.0)
    ctx.run()
    assert ctx.take_host_outbox() == []
    assert _leaf(ctx) == {"s0"}


def test_cancel_withdraws_only_the_named_host_send() -> None:
    """``<cancel>`` leaves other delayed host sends in place."""
    ctx = _start(
        '<send type="x-host" event="ping" delay="500ms" id="h1"/>'
        '<send type="x-host" event="pong" delay="500ms" id="h2"/>'
        '<cancel sendid="h1"/>'
    )
    ctx.advance_time(1.0)
    ctx.run()
    assert _summary(ctx.take_host_outbox()) == [("pong", None, "h2")]


def test_param_becomes_the_entry_data() -> None:
    """``<param>`` values are the entry's ``data``."""
    ctx = _start('<send type="x-host" event="ping"><param name="a" expr="1"/></send>')
    assert _summary(ctx.take_host_outbox()) == [("ping", {"a": 1}, None)]


def test_namelist_becomes_the_entry_data() -> None:
    """``namelist`` locations are the entry's ``data``."""
    ctx = _start('<send type="x-host" event="ping" namelist="n"/>', '<data id="n" expr="7"/>')
    assert _summary(ctx.take_host_outbox()) == [("ping", {"n": 7}, None)]


def test_content_expr_becomes_the_entry_data() -> None:
    """``<content expr>`` reaches the entry's ``data``.

    The shape ``{"content": value}`` is the engine's existing send payload
    (``_build_send_payload``), shared with SCXML sends; the host path does not
    reshape it.
    """
    ctx = _start(
        '<send type="x-host" event="ping"><content expr="payload"/></send>',
        '<data id="payload" expr="\'hello\'"/>',
    )
    assert _summary(ctx.take_host_outbox()) == [("ping", {"content": "hello"}, None)]


@pytest.mark.parametrize(
    "addressing",
    ['target="#_parent"', 'targetexpr="\'#_parent\'"'],
)
def test_target_on_host_send_gives_error_execution(addressing: str) -> None:
    """The host processor has no addresses: a target gives ``error.execution``."""
    ctx = _start(f'<send type="x-host" event="ping" {addressing}/>')
    assert _leaf(ctx) == {"err_exec"}
    assert ctx.take_host_outbox() == []


def test_take_host_outbox_returns_oldest_first_and_clears() -> None:
    """Entries come back in send order, including timer releases, and each call clears."""
    ctx = _start(
        '<send type="x-host" event="first"/>'
        '<send type="x-host" event="later" delay="1s"/>'
        '<send type="x-host" event="second"/>'
        '<send type="x-host" event="soon" delay="500ms"/>'
    )
    assert [e.name for e in ctx.take_host_outbox()] == ["first", "second"]
    assert ctx.take_host_outbox() == []
    ctx.advance_time(2.0)
    ctx.run()
    assert [e.name for e in ctx.take_host_outbox()] == ["soon", "later"]
    assert ctx.take_host_outbox() == []


def test_take_host_outbox_does_not_drain_later_sends() -> None:
    """A take between steps returns only what was sent since the last take."""
    xml = """<scxml xmlns="http://www.w3.org/2005/07/scxml" version="1.0"
      datamodel="ecmascript" initial="a">
      <state id="a">
        <onentry><send type="x-host" event="one"/></onentry>
        <transition event="go" target="b"/>
      </state>
      <state id="b"><onentry><send type="x-host" event="two"/></onentry></state>
    </scxml>"""
    ctx = DocumentContext.from_xml_string(xml, execution_mode=ExecutionMode.LAX)
    ctx.run()
    assert [e.name for e in ctx.take_host_outbox()] == ["one"]
    ctx.enqueue("go")
    ctx.run()
    assert [e.name for e in ctx.take_host_outbox()] == ["two"]


def test_typeexpr_selects_the_host_processor() -> None:
    """``typeexpr`` evaluating to ``x-host`` is a host send.

    Pins a prototype choice (punch list M4, Q2): the base engine never
    evaluated a ``<send typeexpr>``.
    """
    ctx = _start('<send typeexpr="\'x-host\'" event="ping"/>')
    assert [e.name for e in ctx.take_host_outbox()] == ["ping"]
    assert _leaf(ctx) == {"s0"}


def test_ioprocessors_lists_the_host_processor() -> None:
    """``_ioprocessors`` gains a host entry with no location.

    Pins a prototype choice (punch list M4, Q3): whether to bind the entry and
    its ``location`` are open.
    """
    processors = _system_variables("S")["_ioprocessors"]
    assert processors[SCXML_PROCESSOR]["location"] == "#_scxml_S"
    assert HOST_PROCESSOR in processors and processors[HOST_PROCESSOR]["location"] is None


def test_unsupported_send_type_switch_on_gives_error_execution(monkeypatch: pytest.MonkeyPatch) -> None:
    """With the switch on, an unknown send type gives ``error.execution``.

    Pins a prototype choice (punch list M3, Q2): the switch's default, name and
    environment variable are open. The switch is read when the context is built,
    which is also when initial entry runs, so it is set through the environment.
    """
    monkeypatch.setenv(REJECT_UNSUPPORTED_SEND_TYPES_ENV, "1")
    ctx = _start('<send type="http://example.invalid/unknown" event="ping"/>')
    assert ctx.reject_unsupported_send_types is True
    assert _leaf(ctx) == {"err_exec"}


def test_unsupported_send_type_switch_off_keeps_scxml_negative_control(monkeypatch: pytest.MonkeyPatch) -> None:
    """Negative control: with the switch off, an unknown send type is still SCXML."""
    monkeypatch.delenv(REJECT_UNSUPPORTED_SEND_TYPES_ENV, raising=False)
    ctx = _start('<send type="http://example.invalid/unknown" event="ping"/>')
    assert ctx.reject_unsupported_send_types is False
    assert _leaf(ctx) == {"looped"}
    assert ctx.take_host_outbox() == []


def test_untyped_send_still_reaches_own_queue_negative_control() -> None:
    """Negative control: an untyped send is unchanged and never enters the outbox."""
    ctx = _start('<send event="ping"/>')
    assert _leaf(ctx) == {"looped"}
    assert ctx.take_host_outbox() == []


def test_scxml_typed_send_still_reaches_own_queue_negative_control() -> None:
    """Negative control: an SCXML-typed send is unchanged and never enters the outbox."""
    ctx = _start(f'<send type="{SCXML_PROCESSOR}" event="ping"/>')
    assert _leaf(ctx) == {"looped"}
    assert ctx.take_host_outbox() == []
