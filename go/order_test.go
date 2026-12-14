/*
Agent Name: go-converter-order-tests

Part of the scjson project.
Developed by Softoboros Technology Inc.
Licensed under the BSD 1-Clause License.

Check structural and executable order, including repeated occurrences and branch markers.
*/
package main

import (
	"encoding/json"
	"reflect"
	"strings"
	"testing"

	"github.com/beevik/etree"
)

const orderedChart = `<scxml xmlns="http://www.w3.org/2005/07/scxml" version="1.0">
<state id="s"><onentry><if cond="a">
<raise event="one"/><assign location="x" expr="1"/><elseif cond="b"/>
<raise event="two"/><elseif cond="c"/><log/><else/><raise event="last"/>
</if><send event="out"/></onentry>
<state id="inner"/><final id="end"/><state id="later"/></state>
<parallel id="p"><state id="left"/><parallel id="middle"/><state id="right"/></parallel>
<final id="f"/><state id="t"/></scxml>`

func orderSignature(t *testing.T, text string) []string {
	t.Helper()
	doc := etree.NewDocument()
	if err := doc.ReadFromString(text); err != nil {
		t.Fatal(err)
	}
	var result []string
	var walk func(*etree.Element)
	walk = func(n *etree.Element) {
		result = append(result, n.NamespaceURI()+"|"+n.Tag+":"+n.SelectAttrValue("id", "")+n.SelectAttrValue("event", "")+n.SelectAttrValue("cond", ""))
		for _, child := range n.ChildElements() {
			walk(child)
		}
		result = append(result, "/")
	}
	walk(doc.Root())
	return result
}

// TestOrderMixedAndRepeated checks all three order fields on nested owners.
func TestOrderMixedAndRepeated(t *testing.T) {
	for _, omit := range []bool{true, false} {
		data, err := xmlToJSON(orderedChart, omit)
		if err != nil {
			t.Fatal(err)
		}
		var doc map[string]interface{}
		if err := json.Unmarshal([]byte(data), &doc); err != nil {
			t.Fatal(err)
		}
		for key, want := range map[string]string{
			"state_order":     "state parallel final state",
			"region_order":    "state parallel state",
			"execution_order": "raise assign elseif raise elseif log else raise",
		} {
			encoded, _ := json.Marshal(strings.Split(want, " "))
			compact, _ := json.Marshal(doc)
			if !strings.Contains(string(compact), `"`+key+`":`+string(encoded)) {
				t.Errorf("missing %s = %s", key, encoded)
			}
		}
		back, err := jsonToXML(data)
		if err != nil {
			t.Fatal(err)
		}
		if strings.Contains(back, "_order=") || !reflect.DeepEqual(orderSignature(t, back), orderSignature(t, orderedChart)) {
			t.Errorf("lost child sequence: %s", back)
		}
	}
}

// TestOrderExplicitAndLegacy verifies object key order is immaterial.
func TestOrderExplicitAndLegacy(t *testing.T) {
	data := `{"state_order":["state","final","state"],"final":[{"id":"b"}],"state":[{"id":"a"},{"id":"c"}]}`
	xml, err := jsonToXML(data)
	if err != nil {
		t.Fatal(err)
	}
	if !(strings.Index(xml, `id="a"`) < strings.Index(xml, `id="b"`) && strings.Index(xml, `id="b"`) < strings.Index(xml, `id="c"`)) {
		t.Fatal(xml)
	}
	legacy, err := jsonToXML(`{"final":[{"id":"f"}],"parallel":[{"id":"p","parallel":[{"id":"pp"}],"state":[{"id":"ps"}]}],"state":[{"id":"s"}]}`)
	expect := `<scxml xmlns="http://www.w3.org/2005/07/scxml"><state id="s"/><parallel id="p"><state id="ps"/><parallel id="pp"/></parallel><final id="f"/></scxml>`
	if err != nil || !reflect.DeepEqual(orderSignature(t, legacy), orderSignature(t, expect)) {
		t.Fatal(legacy, err)
	}
	for _, data := range []string{`{"state":[{"id":"a"}]}`, `{"state":[{"id":"a"}],"state_order":["state"]}`} {
		xml, err := jsonToXML(data)
		if err != nil {
			t.Fatal(err)
		}
		round, err := xmlToJSON(xml, true)
		if err != nil || strings.Contains(round, "_order") || strings.Contains(xml, "_order") {
			t.Fatal(round, xml, err)
		}
	}
}

// TestOrderRejectInvalid requires errors before any partial XML is returned.
func TestOrderRejectInvalid(t *testing.T) {
	for _, body := range []string{`<else/>`, `<if cond="a"><else/><else/></if>`, `<if cond="a"><else/><elseif cond="b"/></if>`} {
		if _, err := xmlToJSON("<scxml><state><onentry>"+body+"</onentry></state></scxml>", true); err == nil {
			t.Errorf("accepted invalid XML %s", body)
		}
	}
	for _, invalid := range []string{
		`{"state":[{"onentry":[{"else_value":{}}]}]}`,
		`{"state":[{"onentry":[{"if_value":[{"else_value":[{},{}]}]}]}]}`,
		`{"region_order":[]}`, `{"execution_order":[]}`, `{"state_order":null}`, `{"state_order":"state"}`,
		`{"state_order":[0]}`, `{"state_order":["state"]}`, `{"state_order":[],"state":[{}]}`,
		`{"state_order":["state","state"],"state":[{}]}`, `{"state_order":["bogus"]}`,
		`{"parallel":[{"region_order":["final"],"final":[{}]}]}`,
		`{"state":[{"onentry":[{"execution_order":["else"],"else_value":{}}]}]}`,
		`{"state":[{"onentry":[{"execution_order":["log"],"log":[{},{}]}]}]}`,
		`{"state":[{"onentry":[{"if_value":[{"execution_order":["else","elseif"],"else_value":{},"elseif":{"cond":"x"}}]}]}]}`,
	} {
		if result, err := jsonToXML(invalid); err == nil || result != "" {
			t.Errorf("accepted %s", invalid)
		}
	}
}

// TestOrderEmbeddedAndForeign ensures that each embedded chart owns its own order.
func TestOrderEmbeddedAndForeign(t *testing.T) {
	input := `<scxml xmlns="http://www.w3.org/2005/07/scxml" xmlns:x="urn:foreign">
<state id="outer"><invoke><content><scxml version="1.0" initial="nested">
<parallel id="nested"><state id="a"/><parallel id="b"/><state id="c"/></parallel>
<final id="done"/><state id="last"/></scxml></content></invoke></state>
<x:state id="extra"/><final id="end"/></scxml>`
	data, err := xmlToJSON(input, true)
	if err != nil {
		t.Fatal(err)
	}
	xml, err := jsonToXML(data)
	if err != nil {
		t.Fatal(err)
	}
	doc := etree.NewDocument()
	if err := doc.ReadFromString(xml); err != nil {
		t.Fatal(err)
	}
	var sequence []string
	var walk func(*etree.Element)
	walk = func(n *etree.Element) {
		if n.NamespaceURI() == scxmlNS && n.SelectAttrValue("id", "") != "" {
			sequence = append(sequence, n.SelectAttrValue("id", ""))
		}
		for _, child := range n.ChildElements() {
			walk(child)
		}
	}
	walk(doc.Root())
	if strings.Join(sequence, " ") != "outer nested a b c done last end" {
		t.Fatal(xml)
	}
	if !strings.Contains(xml, "urn:foreign") {
		t.Fatal(xml)
	}
}

// TestOrderExtensionAndEmptyChildren exercises namespace collisions and empty payloads.
func TestOrderExtensionAndEmptyChildren(t *testing.T) {
	xml := `<scxml xmlns="http://www.w3.org/2005/07/scxml" xmlns:x="urn:ext"><state id="s"><onentry><script/><x:log/><log/><x:log/></onentry></state></scxml>`
	data, err := xmlToJSON(xml, true)
	if err != nil || !strings.Contains(data, "{urn:ext}log") {
		t.Fatal(data, err)
	}
	back, err := jsonToXML(data)
	if err != nil || !reflect.DeepEqual(orderSignature(t, xml), orderSignature(t, back)) {
		t.Fatal(back, err)
	}
}
