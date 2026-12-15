"""
Agent Name: payload-policy-tests

Part of the scjson project.
Developed by Softoboros Technology Inc.
Licensed under the BSD 1-Clause License.

Discriminating controls for the opt-in reference policy and its observer.
"""
import json

import pytest

from scjson.context import DocumentContext, Event, InternalEvent, SCXMLDocumentHandler, Scxml
from scjson.payload_policy import PayloadPolicy, expression_sites, payload_sites


ROOT_X = (("datamodel", 0), ("data", 0))


def chart(actions, declarations="", entry=""):
    return f"""<scxml xmlns="http://www.w3.org/2005/07/scxml" version="1.0"
                      initial="s" datamodel="ecmascript">
    {declarations}
    <state id="s">
      {entry}
      {actions}
      <transition event="error.execution"><send type="x-host" event="err"/></transition>
      <transition event="error"><send type="x-host" event="alias"/></transition>
    </state></scxml>"""


def model(xml):
    data = json.loads(SCXMLDocumentHandler().xml_to_json(xml))
    return Scxml.model_validate(DocumentContext._prepare_raw_data(data))


def active(xml, fields=(), observer=None):
    policy = PayloadPolicy.for_doc(model(xml), fields)
    return DocumentContext.from_xml_string(xml, payload_policy=policy, payload_observer=observer)


def step(ctx, name, data=None):
    ctx.enqueue(name, data)
    for _ in range(20):
        if not ctx.events:
            return [(e.name, e.data) for e in ctx.take_host_outbox()]
        ctx.microstep()
    pytest.fail("Chart did not settle")


def errors(count=1):
    return [("err", None)] * count + [("alias", None)] * count


@pytest.mark.parametrize("bad", ["abc", True, None, [], {}])
def test_checked_assignment_precedes_write_and_stops_block(bad):
    xml = chart("""
      <transition event="m"><assign location="x" expr="_event.data.x"/>
        <assign location="y" expr="x - 1"/><send type="x-host" event="accepted"/></transition>
      <transition event="show"><send type="x-host" event="state">
        <param name="x" expr="x"/><param name="y" expr="y"/></send></transition>
    """, '<datamodel><data id="x" expr="0"/><data id="y" expr="0"/></datamodel>')
    ctx = active(xml, [ROOT_X])
    assert step(ctx, "m", {"x": 5}) == [("accepted", None)]
    report = [("state", {"x": 5, "y": 4})]
    assert step(ctx, "show") == report
    assert step(ctx, "m", {"x": bad}) == errors()
    assert step(ctx, "show") == report
    legacy = DocumentContext.from_xml_string(xml)
    step(legacy, "m", {"x": bad})
    assert legacy.data_model["x"] == bad


def test_field_selection_is_declaration_specific():
    xml = chart("""
        <transition event="m"><assign location="x" expr="_event.data.x"/>
        <send type="x-host" event="v"><param name="x" expr="x + '!'"/></send></transition>
    """, '<datamodel><data id="x" expr="0"/></datamodel>',
                '<datamodel><data id="x" expr="1"/></datamodel>')
    ctx = active(xml, [ROOT_X])
    assert step(ctx, "m", {"x": "text"}) == [("v", {"x": "text!"})]
    assert ctx.data_model["x"] == 0


def test_nested_binary64_literal_arithmetic_and_concat():
    xml = chart("""
      <transition event="m"><send type="x-host" event="out">
        <param name="nested" expr="_event.data"/>
        <param name="cat" expr="'x' + _event.data.k"/>
        <param name="difference" expr="9007199254740993 - 9007199254740992"/>
      </send></transition>""")
    data = {"a": [True, {"n": 12345678901234567890}], "k": 3.0}
    out = step(active(xml), "m", data)[0][1]
    assert int(out["nested"]["a"][1]["n"]) == 12345678901234567168
    assert out["nested"]["a"][0] is True
    assert out["cat"] == "x3"
    assert out["difference"] == 0
    nested = step(active(xml), "m", {"k": [1, "a", {"b": 2.0}]})[0][1]
    assert nested["cat"] == "x[1, 'a', {'b': 2}]"
    default = step(DocumentContext.from_xml_string(xml), "m", data)[0][1]
    assert default["nested"] == data
    assert default["difference"] == 1 and default["cat"] == "x3.0"


def test_parameter_failures_are_local_and_errors_remain_distinct():
    xml = chart("""
      <transition event="p"><send type="x-host" event="out">
        <param name="k" expr="_event.data.k"/><param name="ab" expr="_event.data.a.b"/>
        <param name="x" expr="_event.data.xs[1]"/>
        <param name="sum" expr="_event.data.xs + _event.data.n"/>
        <param name="lit" expr="7"/></send><send type="x-host" event="after"/></transition>
      <transition event="all"><send type="x-host" event="none">
        <param name="k" expr="_event.data.k"/></send></transition>
    """)
    ctx = active(xml)
    ctx.enqueue("p", {})
    ctx.microstep()
    assert [type(e) for e in ctx.events._q] == [InternalEvent] * 4 + [Event] * 4
    assert [e.name for e in ctx.events._q] == ["error.execution"] * 4 + ["error"] * 4
    while ctx.events:
        ctx.microstep()
    assert [(e.name, e.data) for e in ctx.take_host_outbox()] == [
        ("out", {"lit": 7}), ("after", None), *errors(4)]
    data = {"a": {"b": 2}, "xs": [1, 2], "n": [3]}
    assert step(ctx, "p", data) == [
        ("out", {"ab": 2, "x": 2, "sum": [1, 2, 3], "lit": 7}), ("after", None), *errors()]
    assert step(ctx, "p", dict(data, k=1, n=3)) == [
        ("out", {"k": 1, "ab": 2, "x": 2, "lit": 7}), ("after", None), *errors()]
    assert step(ctx, "all", {}) == [("none", None), *errors()]
    assert step(ctx, "all", {"k": None}) == [("none", {"k": None})]
    default = DocumentContext.from_xml_string(xml)
    assert step(default, "all", {}) == [("none", {"k": None})]


def test_content_failure_null_and_empty_remain_distinct():
    xml = chart("""
      <transition event="ex"><send type="x-host" event="o"><content expr="_event.data.v"/></send>
        <send type="x-host" event="after"/></transition>
      <transition event="empty"><send type="x-host" event="o"><content/></send></transition>
    """)
    ctx = active(xml)
    blank = [("o", None), ("after", None)]
    assert step(ctx, "ex", {}) == blank + errors()
    assert step(ctx, "ex", {"v": None}) == blank
    assert step(ctx, "empty") == [("o", {"content": ""})]
    assert step(DocumentContext.from_xml_string(xml), "ex", {}) == blank


def test_non_host_parameter_keeps_default_behavior():
    xml = chart("""
      <transition event="m"><send event="local"><param name="k" expr="_event.data.k"/></send></transition>
    """)
    for ctx in (active(xml), DocumentContext.from_xml_string(xml)):
        ctx.enqueue("m", {})
        ctx.microstep()
        assert [(e.name, e.data) for e in ctx.events._q] == [("local", {"k": None})]


def test_policy_binding_all_loaders_and_initialization(tmp_path):
    xml = chart("", entry="""
      <onentry><send type="x-host" event="initial">
        <param name="missing" expr="missing"/><param name="k" expr="1"/></send></onentry>""")
    doc = model(xml)
    policy = PayloadPolicy.for_doc(doc)
    source, wire = tmp_path / "s.scxml", tmp_path / "s.scjson"
    source.write_text(xml, encoding="utf8")
    wire.write_text(SCXMLDocumentHandler().xml_to_json(xml), encoding="utf8")
    for factory, arg in [(DocumentContext.from_xml_string, xml), (DocumentContext.from_xml_file, source),
                         (DocumentContext.from_json_file, wire), (DocumentContext.from_doc, doc)]:
        observed = []
        ctx = factory(arg, payload_policy=policy, payload_observer=observed.append)
        assert ctx.take_host_outbox()[0].data == {"k": 1}
        assert observed[0]["kind"] == "expr" and observed[0]["outcome"] == "error"
        assert "payload_policy" not in type(ctx).model_fields
    with pytest.raises(ValueError, match="digest"):
        DocumentContext.from_xml_string(xml.replace('name="k"', 'name="other"'), payload_policy=policy)
    with pytest.raises(ValueError, match="declaration"):
        PayloadPolicy.for_doc(doc, [ROOT_X])
    with pytest.raises(ValueError, match="requires"):
        DocumentContext.from_doc(doc, payload_observer=observed.append)


def test_observe_only_evaluated_occurrences():
    xml = chart("""
      <transition event="m" cond="_event.data.k == 1 || _event.data.skip">
        <if cond="_event.data.k == 0"><send type="x-host" event="same"/>
        <elseif cond="_event.data.k == 1"/><send type="x-host" event="same"/>
        </if>
        <send type="x-host" event="same" delay="100s" id="timer"/>
        <cancel sendid="timer"/>
      </transition>""")
    observed = []
    ctx = active(xml, observer=observed.append)
    assert step(ctx, "m", {"k": 1}) == [("same", None)]
    paths = {p for p, _ in payload_sites(ctx.doc)}
    assert all(row["path"] in paths for row in observed)
    reads = [row for row in observed if row["kind"] == "read"]
    assert [row["path"][-1][0] for row in reads] == ["transition", "if_value", "elseif"]
    assert all(row["index"] == 0 for row in reads)
    sends = [row["path"] for row in observed if row["kind"] == "send"]
    assert len(set(sends)) == 2
    assert expression_sites("_event.data.k + _event.data.k") == (
        ("operator", 0, "+"), ("read", 0, "_event.data.k"), ("read", 1, "_event.data.k"))
    assert step(active(xml), "m", {"k": 1}) == [("same", None)]


def test_boolean_chain_has_individual_short_circuit_witnesses():
    condition = "_event.data.a and _event.data.b and _event.data.c"
    xml = chart('<transition event="m" cond="_event.data.a &amp;&amp; _event.data.b &amp;&amp; _event.data.c"/>')
    assert [i for kind, i, token in expression_sites(condition) if kind == "operator"] == [0, 1]
    observed = []
    ctx = active(xml, observer=observed.append)
    assert step(ctx, "m", {"a": False}) == []
    assert [row["index"] for row in observed if row["kind"] == "operator"] == [0]
    observed.clear()
    assert step(ctx, "m", {"a": True, "b": False}) == []
    assert sorted(row["index"] for row in observed if row["kind"] == "operator") == [0, 1]
    assert [row["index"] for row in observed if row["kind"] == "read"] == [0, 1]
