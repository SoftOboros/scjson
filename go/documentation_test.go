/*
Agent Name: converter-documentation
Part of the scjson project.
Developed by Softoboros Technology Inc.
Licensed under the BSD 1-Clause License.
*/
package main

import (
	"encoding/json"
	"encoding/xml"
	"strings"
	"testing"
)

// TestInlineChartDocumentation checks the wrapper and both inner owners twice.
func TestInlineChartDocumentation(t *testing.T) {
	source := `<scxml><state id="s"><invoke><content><!--chart--><scxml><!--inner--><final id="f"/></scxml><!--wrapper--></content></invoke></state></scxml>`
	for pass := 0; pass < 2; pass++ {
		wire, err := xmlToJSON(source, true)
		if err != nil {
			t.Fatal(err)
		}
		source, err = jsonToXML(wire)
		if err != nil || strings.Count(source, "<!--") != 3 {
			t.Fatal(source, err)
		}
		compact := strings.Join(strings.Fields(source), "")
		for _, pair := range []string{"<!--wrapper--><content", "<!--chart--><scxml", "<!--inner--><final"} {
			if !strings.Contains(compact, pair) {
				t.Fatal(source)
			}
		}
	}
}

// TestDocumentation checks the owner and occurrence of each comment.
func TestDocumentation(t *testing.T) {
	for _, omit := range []bool{true, false} {
		wire, err := xmlToJSON(`<!--root--><scxml><!-- first --><!--second--><state id="s"><!-- a --><onentry><!-- b --><log/><raise event="next"/><!-- c --><log/></onentry><!-- tail --></state><script><!--ignore-->run()</script></scxml><!--after-->`, omit)
		if err != nil {
			t.Fatal(err)
		}
		var chart map[string]interface{}
		if err := json.Unmarshal([]byte(wire), &chart); err != nil {
			t.Fatal(err)
		}
		root, _ := json.Marshal(chart["help_text"])
		if string(root) != `["root","after"]` || strings.Contains(wire, "ignore") {
			t.Fatalf("root help: %s", root)
		}
		back, err := jsonToXML(wire)
		if err != nil || strings.Contains(back, "help_text") || strings.Count(back, "<!--") != 8 {
			t.Fatalf("comments: %s, %v", back, err)
		}
		compact := strings.Join(strings.Fields(back), "")
		for _, text := range []string{"<!--first--><!--second--><!--tail--><state", "<!--b--><log", "<!--c--><log"} {
			if !strings.Contains(compact, text) {
				t.Fatal(back)
			}
		}
	}
}

// TestHelpValidation rejects malformed metadata even when it would be pruned.
func TestHelpValidation(t *testing.T) {
	for _, bad := range []string{"null", "[null]", `"bad"`} {
		if _, err := jsonToXML(`{"help_text":` + bad + `}`); err == nil {
			t.Fatal(bad)
		}
	}
	out, err := jsonToXML(`{"help_text":["a--b-"]}`)
	if err != nil || !strings.Contains(out, "<!--a- -b- -->") {
		t.Fatal(out, err)
	}
}

// TestUnresolvedInclude checks expanded names and the fallback subtree.
func TestUnresolvedInclude(t *testing.T) {
	plain, err := xmlToJSON(`<scxml><datamodel><data><books xmlns=""><book/></books></data></datamodel></scxml>`, true)
	if err != nil || strings.Contains(plain, "{}book") || !strings.Contains(plain, `"book"`) {
		t.Fatal(plain, err)
	}
	wire, err := xmlToJSON(`<scxml xmlns="http://www.w3.org/2005/07/scxml" xmlns:i="http://www.w3.org/2001/XInclude"><i:include href="missing.xml"><i:fallback><state id="f"/></i:fallback></i:include><i:include href="second.xml"/></scxml>`, true)
	if err != nil || !strings.Contains(wire, `"other_element"`) {
		t.Fatal(wire, err)
	}
	out, err := jsonToXML(wire)
	if err != nil {
		t.Fatal(err)
	}
	var root struct {
		Includes []struct {
			Fallback *struct {
				State *struct{} `xml:"http://www.w3.org/2005/07/scxml state"`
			} `xml:"http://www.w3.org/2001/XInclude fallback"`
		} `xml:"http://www.w3.org/2001/XInclude include"`
	}
	if err := xml.Unmarshal([]byte(out), &root); err != nil || len(root.Includes) != 2 ||
		root.Includes[0].Fallback == nil || root.Includes[0].Fallback.State == nil {
		t.Fatal(out, err)
	}
}
