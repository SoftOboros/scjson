"""
Agent Name: payload-vector-search

Part of the scjson project.
Developed by Softoboros Technology Inc.
Licensed under the BSD 1-Clause License.

Payload search, file integrity and independent replay controls.
"""
import hashlib
import json

import pytest

from scjson.context import SCXMLDocumentHandler
from vector_lib.payload import generate_payload_vectors, replay_payload_vectors, _load, _run
from vector_lib.payload_inputs import discover, encode


def chart(tmp_path, content):
    source = tmp_path / "case.scxml"
    source.write_text('<scxml xmlns="http://www.w3.org/2005/07/scxml" version="1.0" '
                      'datamodel="ecmascript" initial="s">' + content + '</scxml>', encoding="utf8")
    return source


def branches(tmp_path):
    return chart(tmp_path, """
      <state id="s">
        <transition event="left" target="a"><send event="out" type="x-host">
          <param name="side" expr="'left'"/></send></transition>
        <transition event="right" target="b"><send event="out" type="x-host">
          <param name="side" expr="'right'"/></send></transition>
      </state><final id="a"/><final id="b"/>""")


def test_exclusive_branches_need_two_fresh_tapes(tmp_path):
    source = branches(tmp_path)
    output = generate_payload_vectors(source, out_dir=tmp_path)
    result = replay_payload_vectors(source, output)
    assert result["status"] == "covered" and result["tapes"] == 2
    data = json.loads(output.read_bytes())
    assert [t["history"][0]["configuration"] for t in data["tapes"]] == [["s"], ["s"]]
    assert [t["history"][-1]["outbox"] for t in data["tapes"]] == [
        [["out", {"side": "left"}]], [["out", {"side": "right"}]]]
    data["tapes"].pop()
    output.write_text(encode(data))
    with pytest.raises(ValueError, match="coverage"):
        replay_payload_vectors(source, output)


@pytest.mark.parametrize("attack", ["reset", "policy", "file", "digest", "observation", "chart", "metadata"])
def test_replay_rejects_stale_or_incomplete_evidence(tmp_path, attack):
    source = branches(tmp_path)
    path = generate_payload_vectors(source, out_dir=tmp_path)
    data = json.loads(path.read_bytes())
    if attack in ("reset", "policy", "chart"):
        data[attack] = "stale"
    elif attack == "file":
        data["tapes"][0]["file"] = "../bad"
    elif attack == "digest":
        (tmp_path / data["tapes"][0]["file"]).write_bytes(b"")
    elif attack == "metadata":
        data.pop("truncated")
    else:
        data["tapes"][0]["observations"].clear()
    path.write_text(encode(data))
    with pytest.raises(ValueError):
        replay_payload_vectors(source, path)


def test_same_expression_separate_sites_and_skipped_operand(tmp_path):
    source = chart(tmp_path, """
      <state id="s">
        <transition event="a" cond="_event.data.k &gt; 1"/>
        <transition event="b" cond="_event.data.k &gt; 1"/>
        <transition event="c" cond="false &amp;&amp; _event.data.v == 1"/>
      </state>""")
    path = generate_payload_vectors(source, out_dir=tmp_path, max_depth=1)
    report = replay_payload_vectors(source, path)
    assert report["status"] == "shortfall"
    assert any("/transition/2/read/" in key for key in report["missing"])
    assert all("/transition/2/" in key for key in report["missing"])
    data = json.loads(path.read_bytes())
    for index in (0, 1):
        kinds = data["matrix"][f"/state/0/transition/{index}/read/0"]
        assert {v[0] for v in kinds} >= {"number", "boolean", "string", "array", "object", "null", "error"}


def test_data_presence_and_object_order(tmp_path):
    source = chart(tmp_path, """
      <state id="s"><transition event="m"><send type="x-host" event="echo">
        <content expr="_event.data"/></send></transition></state>""")
    doc, policy = _load(source, ())
    inventory = discover(doc)
    assert {"event": "m"} in inventory.events
    assert {"event": "m", "data": None} in inventory.events
    items = [v for v in inventory.events if v.get("data") == {"a": 1, "b": 2}]
    assert len(items) == 2
    outputs = [_run(doc, policy, inventory.sites, [v])[-1][-1]["outbox"] for v in items]
    assert encode(outputs[0]) != encode(outputs[1])
    for event in inventory.events[:2]:
        assert json.loads(encode(_run(doc, policy, inventory.sites, [event])[0])) == [event]


def test_non_null_read_and_indexed_arrays(tmp_path):
    source = chart(tmp_path, """
      <state id="s"><transition event="m"><send type="x-host" event="out">
        <param name="v" expr="_event.data.xs[1].v"/></send></transition></state>""")
    doc, policy = _load(source, ())
    inv = discover(doc)
    def evidence(value):
        tape = [{"event": "m", "data": {"xs": [None, {"v": value}]}}]
        _, observations, _ = _run(doc, policy, inv.sites, tape)
        return next(item for item in observations if "/read/" in item["site"])
    assert not evidence(None)["witness"]
    assert evidence(0)["witness"] and evidence(False)["witness"]
    manifest = generate_payload_vectors(source, out_dir=tmp_path)
    assert replay_payload_vectors(source, manifest)["status"] == "covered"


def test_identity_across_xml_and_json_and_timing(tmp_path):
    source = chart(tmp_path, """
      <state id="s"><onentry>
        <send type="x-host" event="stop" id="removed" delay="1s"><param name="a" expr="1"/></send>
        <cancel sendid="removed"/>
        <send type="x-host" event="keep" delay="2s"><param name="a" expr="2"/></send>
      </onentry></state>""")
    wire = tmp_path / "case.scjson"
    wire.write_text(SCXMLDocumentHandler().xml_to_json(source.read_text()))
    manifest = generate_payload_vectors(source, out_dir=tmp_path)
    assert replay_payload_vectors(wire, manifest)["status"] == "covered"
    data = json.loads(manifest.read_bytes())
    tape, = data["tapes"]
    assert len(tape["observations"]) == 2
    assert len((tmp_path / tape["file"]).read_text().splitlines()) == 1
    assert [step["outbox"] for step in tape["history"]] == [[], [["keep", {"a": 2}]]]


@pytest.mark.parametrize("budget", [{"max_candidates": 1}, {"time_budget_ms": 0}])
def test_reduced_and_limited(tmp_path, budget):
    source = chart(tmp_path, """
      <parallel id="s"><state id="a"><transition event="m">
        <send type="x-host" event="o"><param name="v" expr="_event.data.k"/></send>
      </transition></state><state id="b"/></parallel>""")
    output = generate_payload_vectors(source, out_dir=tmp_path, **budget)
    data = json.loads(output.read_bytes())
    assert data["effective_depth"] == 2 and data["reduced"]
    assert data["truncated"] and data["candidates"] <= 1
    assert replay_payload_vectors(source, output)["status"] == "limited"


def test_second_level_survey_and_named_witnesses(tmp_path):
    source = chart(tmp_path, """
      <state id="s"><transition event="enter" target="t"/></state>
      <state id="t"><transition event="go">
        <send type="x-host" event="out"><param name="x" expr="_event.data.k + 1"/></send>
      </transition></state>""")
    manifest = generate_payload_vectors(source, out_dir=tmp_path)
    data = json.loads(manifest.read_bytes())
    read = next(key for key in data["sites"] if "/read/" in key)
    assert {v[0] for v in data["matrix"][read]} >= {
        "number", "string", "boolean", "object", "array", "null", "error"}
    tape, = data["tapes"]
    rows = tape["observations"]
    for kind in ("read", "expr", "operator", "send"):
        tape["observations"] = [row for row in rows if f"/{kind}/" not in row["site"]]
        assert len(tape["observations"]) < len(rows)
        manifest.write_bytes(encode(data).encode())
        with pytest.raises(ValueError, match="observation"):
            replay_payload_vectors(source, manifest)


@pytest.mark.parametrize("key,value", [
    ("matrix", {}), ("rejected", [{}]), ("max_candidates", 0), ("candidates", -1),
    ("time_budget_ms", False), ("effective_depth", 10), ("max_depth", 0),
    ("truncated", True), ("tapes", []), ("missing", None), ("status", "limited"),
])
def test_replay_checks_survey_metadata(tmp_path, key, value):
    source = branches(tmp_path)
    manifest = generate_payload_vectors(source, out_dir=tmp_path)
    data = json.loads(manifest.read_bytes())
    data[key] = value
    manifest.write_bytes(encode(data).encode())
    with pytest.raises(ValueError):
        replay_payload_vectors(source, manifest)


@pytest.mark.parametrize("replacement", [
    '{"event":"left","data":null}', '{"event":"fake","event":"left"}',
    '{"event":"left","data":NaN}', '{"event":"left","data":"other"}',
    '{"advance_time":1}\n{"event":"left"}',
])
def test_rehashed_tapes_must_reproduce_exact_inputs(tmp_path, replacement):
    source = branches(tmp_path)
    manifest = generate_payload_vectors(source, out_dir=tmp_path)
    data = json.loads(manifest.read_bytes())
    tape = data["tapes"][0]
    content = (replacement + "\n").encode()
    (tmp_path / tape["file"]).write_bytes(content)
    tape["sha256"] = hashlib.sha256(content).hexdigest()
    manifest.write_bytes(encode(data).encode())
    with pytest.raises(ValueError, match="inputs"):
        replay_payload_vectors(source, manifest)


@pytest.mark.parametrize("send", [
    """<send typeexpr="'x-host'" event="o"><param name="v" expr="7"/></send>""",
    """<send type="x-host" event="o"><param name="v" expr="_event.data.items"/></send>""",
])
def test_unsupported_sites_cannot_pass(tmp_path, send):
    source = chart(tmp_path, f'<state id="s"><transition event="a">{send}</transition></state>')
    manifest = generate_payload_vectors(source, out_dir=tmp_path, max_depth=1)
    assert replay_payload_vectors(source, manifest)["status"] == "unreadable"


def test_null_model_stays_on_legacy_path(tmp_path):
    source = chart(tmp_path, '<state id="s"/>')
    source.write_text(source.read_text().replace("ecmascript", "null"))
    with pytest.raises(ValueError, match="explicit"):
        generate_payload_vectors(source, out_dir=tmp_path)
    assert not (tmp_path / "payload-manifest.json").exists()
