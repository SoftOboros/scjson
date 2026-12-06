package pptx

import (
	"archive/zip"
	"bytes"
	"encoding/json"
	"strings"
	"testing"
)

const sampleChart = `{
 "name":"Fixture", "state":[{"id":"Nested","state":[{"id":"Ready",
 "other_attributes":{"POSITION_X":"218.25","position_y":112},
 "transition":[{"event":"go","target":["Done"],"other_attributes":{
 "vendorID":"A","vendorId":"B","transition_drawing":{"version":1,"branches":[{"target":"Done",
 "outgoing":{"sheet":"Nested","path":{"from":"free","to":"free","start":{"x":396,"y":144},"segments":[
 {"kind":"line","end":{"x":480,"y":146}},
 {"kind":"cubic","first":{"x":513,"y":132},"second":{"x":580,"y":120},"end":{"x":640,"y":147}}]}}}]} }},
 {"event":"again"}]}]}], "final":[{"id":"Done"}], "version":1
}`

func TestCompleteInterchange(t *testing.T) {
	for _, view := range []string{"tabular", "bubble", "both"} {
		t.Run(view, func(t *testing.T) {
			deck, _, _, err := Export([]byte(sampleChart), view)
			if err != nil {
				t.Fatal(err)
			}
			chart, raw, _, err := Import(deck, ImportOptions{})
			if err != nil {
				t.Fatal(err)
			}
			if !bytes.Equal(chart, []byte(sampleChart)) {
				t.Fatalf("chart changed: %s", chart)
			}
			var rep review
			if err = json.Unmarshal(raw, &rep); err != nil {
				t.Fatal(err)
			}
			if rep.Scope != "complete" || len(rep.Changes) != 0 || len(rep.Conflicts) != 0 || len(rep.Diagnostics) != 0 {
				t.Fatalf("expected a clean review, got %s", raw)
			}
			admitted, err := inspect(deck, nil, nil)
			if err != nil {
				t.Fatal(err)
			}
			if view != "tabular" {
				if len(admitted.Pairs) != 1 {
					t.Fatalf("expected one pair, got %v", admitted.Pairs)
				}
				found := false
				for _, binding := range admitted.bindings {
					paths := find(binding.shape, a, "path")
					if len(paths) == 1 && paths[0].child(a, "lnTo") != nil && paths[0].child(a, "cubicBezTo") != nil {
						found = true
					}
				}
				if !found {
					t.Fatal("missing native mixed route")
				}
			}
		})
	}
}
func TestRejectsDuplicateCanonicalKeys(t *testing.T) {
	_, _, _, err := Export([]byte(`{"state":[{"id":"A","other_attributes":{"vendorID":2,"vendorID":3}}]}`), "both")
	if err == nil || !strings.Contains(err.Error(), "duplicate JSON key") {
		t.Fatalf("expected refusal, got %v", err)
	}
}
func TestRejectsCaseInsensitiveDuplicateZIPParts(t *testing.T) {
	var data bytes.Buffer
	z := zip.NewWriter(&data)
	for _, entry := range []string{"ppt/presentation.xml", "PPT/Presentation.xml"} {
		part, err := z.Create(entry)
		if err != nil {
			t.Fatal(err)
		}
		if _, err = part.Write([]byte("<p/>")); err != nil {
			t.Fatal(err)
		}
	}
	if err := z.Close(); err != nil {
		t.Fatal(err)
	}
	if _, err := openArchive(data.Bytes()); err == nil || !strings.Contains(err.Error(), "package-parts") {
		t.Fatalf("expected refusal, got %v", err)
	}
}
