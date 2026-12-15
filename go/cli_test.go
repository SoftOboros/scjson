/*
Agent Name: go-cli-tests

Part of the scjson project.
Developed by Softoboros Technology Inc.
Licensed under the BSD 1-Clause License.
*/

package main

import (
	"encoding/json"
	"encoding/xml"
	"os"
	"os/exec"
	"path/filepath"
	"testing"
)

// TestProcessorAlias verifies the raw XML before defaults can be restored.
func TestProcessorAlias(t *testing.T) {
	src := `<scxml xmlns="http://www.w3.org/2005/07/scxml"><state>
		<onentry><send type="scxml"/><send typeexpr="p"/><send type="x-host"/>
		<assign location="v" type="replacechildren"/></onentry>
		<invoke type="scxml"/><invoke typeexpr="q"/><invoke type="urn:processor"/>
	</state></scxml>`
	wire, err := xmlToJSON(src, true)
	if err != nil {
		t.Fatal(err)
	}
	out, err := jsonToXML(wire)
	if err != nil {
		t.Fatal(err)
	}
	type action struct {
		Type *string `xml:"type,attr"`
		Expr string  `xml:"typeexpr,attr"`
	}
	var doc struct {
		Sends   []action `xml:"state>onentry>send"`
		Invokes []action `xml:"state>invoke"`
		Assign  action   `xml:"state>onentry>assign"`
	}
	if err := xml.Unmarshal([]byte(out), &doc); err != nil {
		t.Fatal(err)
	}
	check := func(items []action, expr, literal string) {
		t.Helper()
		if len(items) != 3 || items[0].Type != nil || items[1].Type != nil || items[1].Expr != expr ||
			items[2].Type == nil || *items[2].Type != literal {
			t.Fatal(out)
		}
	}
	check(doc.Sends, "p", "x-host")
	check(doc.Invokes, "q", "urn:processor")
	if doc.Assign.Type == nil || *doc.Assign.Type != "replacechildren" {
		t.Fatal(out)
	}
}

// TestSendDelay checks CONV-J key presence separately from the string value.
func TestSendDelay(t *testing.T) {
	for _, tc := range []struct {
		attrs   string
		present bool
		delay   string
	}{
		{"event='e'", false, ""},
		{"eventexpr='name'", false, ""},
		{"event='e' delayexpr='timer'", false, ""},
		{"event='e' target='#_internal'", false, ""},
		{"event='e' target='_internal'", false, ""},
		{"event='e' delay='0s'", true, "0s"},
		{"event='e' delay='2s'", true, "2s"},
		{"event='e' delay='500ms'", true, "500ms"},
		{"event='e' delay=''", true, ""},
		{"event='e' delay='  '", true, "  "},
	} {
		t.Run(tc.attrs, func(t *testing.T) {
			src := "<scxml xmlns='http://www.w3.org/2005/07/scxml'><state id='s'><transition event='go'><send " + tc.attrs + "/></transition></state></scxml>"
			for _, omit := range []bool{true, false} {
				wire, err := xmlToJSON(src, omit)
				if err != nil {
					t.Fatal(err)
				}
				var doc struct {
					State []struct {
						Transition []struct{ Send []map[string]any }
					}
				}
				if err := json.Unmarshal([]byte(wire), &doc); err != nil {
					t.Fatal(err)
				}
				value, found := doc.State[0].Transition[0].Send[0]["delay"]
				if tc.present && (!found || value != tc.delay) || !tc.present && (value != nil || omit && found) {
					t.Fatalf("omit=%t, delay=%#v, present=%t", omit, value, found)
				}
				checkDelayExport(t, wire, tc.present, tc.delay)
			}
		})
	}
	checkDelayExport(t, `{"state":[{"transition":[{"send":[{"event":"e","delay":null}]}]}]}`, false, "")
}

func checkDelayExport(t *testing.T, wire string, present bool, want string) {
	t.Helper()
	out, err := jsonToXML(wire)
	if err != nil {
		t.Fatal(err)
	}
	var doc struct {
		Send *struct {
			Delay *string `xml:"delay,attr"`
		} `xml:"state>transition>send"`
	}
	if err := xml.Unmarshal([]byte(out), &doc); err != nil {
		t.Fatal(err)
	}
	if doc.Send == nil || (doc.Send.Delay != nil) != present || present && *doc.Send.Delay != want {
		t.Fatalf("expected delay %q, present=%t, got %s", want, present, out)
	}
}

func createScxml() string {
	return `<scxml xmlns="http://www.w3.org/2005/07/scxml"/>`
}

func createScjson() string {
	obj := map[string]interface{}{
		"version":             1.0,
		"datamodel_attribute": "null",
	}
	b, _ := json.MarshalIndent(obj, "", "  ")
	return string(b)
}

func TestSingleJsonConversion(t *testing.T) {
	dir := t.TempDir()
	xmlPath := filepath.Join(dir, "sample.scxml")
	os.WriteFile(xmlPath, []byte(createScxml()), 0o644)

	cmd := exec.Command("go", "run", ".", "json", xmlPath)
	cmd.Dir = "./"
	out, err := cmd.CombinedOutput()
	if err != nil {
		t.Fatalf("command failed: %v, out=%s", err, string(out))
	}

	outPath := filepath.Join(dir, "sample.scjson")
	data, err := os.ReadFile(outPath)
	if err != nil {
		t.Fatalf("output not found: %v", err)
	}
	var m map[string]interface{}
	json.Unmarshal(data, &m)
	if m["version"] != 1.0 {
		t.Errorf("expected version 1.0")
	}
}

func TestDirectoryJsonConversion(t *testing.T) {
	dir := t.TempDir()
	srcDir := filepath.Join(dir, "src")
	os.Mkdir(srcDir, 0o755)
	for _, n := range []string{"a", "b"} {
		os.WriteFile(filepath.Join(srcDir, n+".scxml"), []byte(createScxml()), 0o644)
	}

	cmd := exec.Command("go", "run", ".", "json", srcDir)
	cmd.Dir = "./"
	out, err := cmd.CombinedOutput()
	if err != nil {
		t.Fatalf("command failed: %v, %s", err, string(out))
	}
	for _, n := range []string{"a", "b"} {
		if _, err := os.Stat(filepath.Join(srcDir, n+".scjson")); err != nil {
			t.Errorf("missing %s.scjson", n)
		}
	}
}

func TestSingleXmlConversion(t *testing.T) {
	dir := t.TempDir()
	jsonPath := filepath.Join(dir, "sample.scjson")
	os.WriteFile(jsonPath, []byte(createScjson()), 0o644)

	cmd := exec.Command("go", "run", ".", "xml", jsonPath)
	cmd.Dir = "./"
	out, err := cmd.CombinedOutput()
	if err != nil {
		t.Fatalf("command failed: %v, %s", err, string(out))
	}
	outPath := filepath.Join(dir, "sample.scxml")
	data, err := os.ReadFile(outPath)
	if err != nil {
		t.Fatalf("output not found: %v", err)
	}
	if string(data) == "" {
		t.Errorf("no data")
	}
}

func TestDirectoryXmlConversion(t *testing.T) {
	dir := t.TempDir()
	srcDir := filepath.Join(dir, "jsons")
	os.Mkdir(srcDir, 0o755)
	for _, n := range []string{"x", "y"} {
		os.WriteFile(filepath.Join(srcDir, n+".scjson"), []byte(createScjson()), 0o644)
	}

	cmd := exec.Command("go", "run", ".", "xml", srcDir)
	cmd.Dir = "./"
	out, err := cmd.CombinedOutput()
	if err != nil {
		t.Fatalf("command failed: %v, %s", err, string(out))
	}
	for _, n := range []string{"x", "y"} {
		if _, err := os.Stat(filepath.Join(srcDir, n+".scxml")); err != nil {
			t.Errorf("missing %s.scxml", n)
		}
	}
}
