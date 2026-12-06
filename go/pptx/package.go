// Package pptx implements the scjson PowerPoint interchange.
package pptx

import (
	"archive/zip"
	"bytes"
	"crypto/rand"
	"crypto/sha256"
	"encoding/base64"
	"encoding/json"
	"encoding/xml"
	"fmt"
	"io"
	"maps"
	"net/url"
	"path"
	"regexp"
	"slices"
	"strings"
	"unicode/utf8"
)

const (
	p           = "http://schemas.openxmlformats.org/presentationml/2006/main"
	a           = "http://schemas.openxmlformats.org/drawingml/2006/main"
	r           = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
	pkg         = "http://schemas.openxmlformats.org/package/2006/relationships"
	ds          = "http://schemas.openxmlformats.org/officeDocument/2006/customXml"
	ns          = "urn:scjson:pptx:baseline:1"
	MaxFile     = 32 << 20
	MaxExpanded = 128 << 20
	maxEntries  = 4096
)

type object = map[string]any

func bad(code, detail string) error {
	if detail == "" {
		return fmt.Errorf("%s", code)
	}
	return fmt.Errorf("%s: %s", code, detail)
}
func digest(data []byte) string { return fmt.Sprintf("%X", sha256.Sum256(data)) }
func encode(data []byte) string { return base64.StdEncoding.EncodeToString(data) }
func decode(text string) ([]byte, error) {
	if strings.ContainsAny(text, "\r\n") {
		return nil, bad("invalid-baseline", "invalid base64")
	}
	return base64.StdEncoding.Strict().DecodeString(text)
}
func uuid() (string, error) {
	var b [16]byte
	if _, err := rand.Read(b[:]); err != nil {
		return "", err
	}
	b[6] = b[6]&15 | 64
	b[8] = b[8]&63 | 128
	return fmt.Sprintf("%X-%X-%X-%X-%X", b[:4], b[4:6], b[6:8], b[8:10], b[10:]), nil
}
func obj(v any) object                    { m, _ := v.(object); return m }
func arr(v any) []any                     { m, _ := v.([]any); return m }
func str(v any) string                    { s, _ := v.(string); return s }
func keys[T any](m map[string]T) []string { return slices.Sorted(maps.Keys(m)) }
func jsonObject(data []byte) (object, error) {
	if len(data) > MaxExpanded || !utf8.Valid(data) {
		return nil, bad("invalid-json", "size or encoding")
	}
	dec := json.NewDecoder(bytes.NewReader(data))
	dec.UseNumber()
	value, err := jsonValue(dec, 0)
	if err != nil {
		return nil, bad("invalid-json", err.Error())
	}
	if doc := obj(value); doc != nil {
		if _, err = dec.Token(); err == io.EOF {
			return doc, nil
		}
	}
	return nil, bad("invalid-json", "expected one JSON object")
}
func jsonValue(dec *json.Decoder, depth int) (any, error) {
	if depth > 128 {
		return nil, bad("json-depth", "")
	}
	token, err := dec.Token()
	if err != nil {
		return nil, err
	}
	switch token {
	case json.Delim('{'):
		result := object{}
		for dec.More() {
			name, err := dec.Token()
			if err != nil {
				return nil, err
			}
			key, ok := name.(string)
			if !ok {
				return nil, bad("invalid-object-key", "")
			}
			if _, seen := result[key]; seen {
				return nil, bad("duplicate JSON key", key)
			}
			result[key], err = jsonValue(dec, depth+1)
			if err != nil {
				return nil, err
			}
		}
		_, err = dec.Token()
		return result, err
	case json.Delim('['):
		result := []any{}
		for dec.More() {
			value, err := jsonValue(dec, depth+1)
			if err != nil {
				return nil, err
			}
			result = append(result, value)
		}
		_, err = dec.Token()
		return result, err
	default:
		return token, nil
	}
}

type descriptor struct {
	Chart string `json:"chart"`
	View  string `json:"view"`
	Sheet string `json:"sheet"`
	Role  string `json:"role"`
	Host  object `json:"host"`
	Pair  string `json:"pair,omitempty"`
}
type chartRecord struct {
	ID       string `json:"id"`
	Encoding string `json:"encoding"`
	SCJSON   string `json:"scjson"`
	Digest   string `json:"digest"`
}
type manifest struct {
	Version   int                   `json:"version"`
	Instance  string                `json:"instance"`
	Scope     string                `json:"scope"`
	Views     []string              `json:"views"`
	Roots     []string              `json:"roots"`
	Charts    []chartRecord         `json:"charts"`
	Positions object                `json:"positions"`
	Objects   map[string]descriptor `json:"objects"`
	Pairs     map[string][]string   `json:"pairs"`
	Omitted   []string              `json:"omitted,omitempty"`
}
type baseline struct {
	manifest
	data   []byte
	digest string
	charts map[string][]byte
}

var idRE = regexp.MustCompile("^[A-Z0-9][A-Z0-9_./:-]*$")
var uuidRE = regexp.MustCompile("^[A-F0-9]{8}(-[A-F0-9]{4}){3}-[A-F0-9]{12}$")

func parseBaseline(data []byte) (*baseline, error) {
	if _, err := jsonObject(data); err != nil {
		return nil, bad("invalid-baseline", err.Error())
	}
	b := &baseline{data: data, digest: digest(data), charts: map[string][]byte{}}
	dec := json.NewDecoder(bytes.NewReader(data))
	dec.UseNumber()
	if err := dec.Decode(&b.manifest); err != nil {
		return nil, bad("invalid-baseline", err.Error())
	}
	if b.Version != 1 {
		return nil, bad("unsupported-manifest-version", "")
	}
	if !uuidRE.MatchString(b.Instance) || b.Scope != "complete" && b.Scope != "selected" ||
		len(b.Views) == 0 || len(b.Roots) == 0 || b.Positions == nil || len(b.Objects) == 0 || b.Pairs == nil {
		return nil, bad("invalid-baseline", "missing or invalid manifest inventory")
	}
	views := map[string]bool{}
	for _, view := range b.Views {
		if views[view] || view != "TABULAR" && view != "BUBBLE" {
			return nil, bad("invalid-baseline", "invalid views")
		}
		views[view] = true
	}
	for _, item := range b.Charts {
		if item.ID == "" || b.charts[item.ID] != nil {
			return nil, bad("invalid-baseline", "duplicate or missing chart ID")
		}
		if item.Encoding != "base64" {
			return nil, bad("unsupported-baseline-encoding", item.ID)
		}
		data, err := decode(item.SCJSON)
		if err != nil {
			return nil, bad("invalid-baseline", err.Error())
		}
		if digest(data) != item.Digest {
			return nil, bad("chart-digest-mismatch", item.ID)
		}
		if _, err = jsonObject(data); err != nil {
			return nil, bad("invalid-baseline", err.Error())
		}
		b.charts[item.ID] = data
	}
	roots := map[string]bool{}
	for _, root := range b.Roots {
		if roots[root] || b.charts[root] == nil {
			return nil, bad("invalid-baseline", "invalid roots")
		}
		roots[root] = true
	}
	omitted := map[string]bool{}
	for _, key := range b.Omitted {
		if omitted[key] || b.Objects[key].Chart == "" || b.Scope != "selected" {
			return nil, bad("invalid-baseline", "invalid omitted object "+key)
		}
		omitted[key] = true
	}
	for key, m := range b.Objects {
		if !idRE.MatchString(key) || !views[m.View] || b.charts[m.Chart] == nil || !idRE.MatchString(m.Role) || !idRE.MatchString(m.Sheet) || len(m.Host) == 0 {
			return nil, bad("invalid-baseline", "invalid object "+key)
		}
		if m.Pair != "" && !slices.Contains(b.Pairs[m.Pair], key) {
			return nil, bad("invalid-baseline", "undeclared pair on "+key)
		}
	}
	for key, members := range b.Pairs {
		if !idRE.MatchString(key) || len(members) != 2 || members[0] == members[1] {
			return nil, bad("invalid-baseline", "invalid pair "+key)
		}
		left, right := b.Objects[members[0]], b.Objects[members[1]]
		if left.Pair != key || right.Pair != key || left.Chart != right.Chart || left.View != right.View || left.Sheet == right.Sheet ||
			!(left.Role == "INPUT" && right.Role == "OUTPUT" || left.Role == "OUTPUT" && right.Role == "INPUT") {
			return nil, bad("invalid-baseline", "inconsistent pair "+key)
		}
	}
	return b, nil
}
func (b *baseline) tags(key string) map[string]string {
	m, ok := b.Objects[key]
	if !ok {
		return nil
	}
	tags := map[string]string{"SCJSON_OBJECT": key, "SCJSON_INSTANCE": b.Instance, "SCJSON_BASELINE": b.digest,
		"SCJSON_VIEW": m.View, "SCJSON_SHEET": m.Sheet, "SCJSON_ROLE": m.Role}
	if m.Pair != "" {
		tags["SCJSON_PAIR"] = m.Pair
	}
	return tags
}

type element struct {
	name     xml.Name
	attrs    []xml.Attr
	text     string
	children []*element
}

func (e *element) is(space, name string) bool {
	return e != nil && e.name.Space == space && e.name.Local == name
}
func (e *element) attrNS(space, name string) string {
	if e != nil {
		for _, x := range e.attrs {
			if x.Name.Space == space && x.Name.Local == name {
				return x.Value
			}
		}
	}
	return ""
}
func (e *element) attr(name string) string { return e.attrNS("", name) }
func (e *element) child(space, name string) *element {
	if e != nil {
		for _, n := range e.children {
			if n.is(space, name) {
				return n
			}
		}
	}
	return nil
}
func (e *element) all(space, name string) []*element {
	var out []*element
	if e != nil {
		for _, n := range e.children {
			if n.is(space, name) {
				out = append(out, n)
			}
		}
	}
	return out
}
func parseXML(data []byte) (*element, error) {
	dec := xml.NewDecoder(bytes.NewReader(data))
	var root *element
	var stack []*element
	var chars strings.Builder
	flush := func() {
		if len(stack) > 0 && chars.Len() > 0 {
			stack[len(stack)-1].text += chars.String()
		}
		chars.Reset()
	}
	for {
		token, err := dec.Token()
		if err == io.EOF {
			if root == nil {
				return nil, bad("invalid-package", "missing XML element")
			}
			return root, nil
		}
		if err != nil {
			return nil, bad("invalid-package", err.Error())
		}
		switch t := token.(type) {
		case xml.Directive:
			return nil, bad("document-type", "")
		case xml.StartElement:
			flush()
			if len(stack) >= 128 || len(stack) == 0 && root != nil {
				return nil, bad("invalid-package", "invalid XML nesting")
			}
			node := &element{name: t.Name, attrs: t.Attr}
			if len(stack) == 0 {
				root = node
			} else {
				parent := stack[len(stack)-1]
				parent.children = append(parent.children, node)
			}
			stack = append(stack, node)
		case xml.EndElement:
			flush()
			stack = stack[:len(stack)-1]
		case xml.CharData:
			if len(stack) == 0 && strings.TrimSpace(string(t)) != "" {
				return nil, bad("invalid-package", "unexpected text outside XML element")
			}
			if len(stack) > 0 {
				chars.Write(t)
			}
		}
	}
}

type archive struct {
	files    map[string]*zip.File
	elements map[string]*element
}

func openArchive(data []byte) (*archive, error) {
	if len(data) > MaxFile {
		return nil, bad("package-size", "")
	}
	z, err := zip.NewReader(bytes.NewReader(data), int64(len(data)))
	if err != nil {
		return nil, bad("invalid-package", err.Error())
	}
	if len(z.File) > maxEntries {
		return nil, bad("package-parts", "")
	}
	result := &archive{files: map[string]*zip.File{}, elements: map[string]*element{}}
	seen := map[string]bool{}
	var size uint64
	for _, file := range z.File {
		name := strings.TrimSuffix(file.Name, "/")
		folded := strings.ToLower(name)
		if file.Flags&1 != 0 {
			return nil, bad("encrypted-package", name)
		}
		if path.Clean(name) != name || strings.HasPrefix(name, "/") || name == ".." || strings.HasPrefix(name, "../") ||
			strings.Contains(name, "\\") || seen[folded] || file.UncompressedSize64 > MaxExpanded-size {
			return nil, bad("package-parts", name)
		}
		seen[folded] = true
		size += file.UncompressedSize64
		if name == file.Name {
			result.files[name] = file
		}
	}
	return result, nil
}
func (z *archive) element(name string) (*element, error) {
	if element := z.elements[name]; element != nil {
		return element, nil
	}
	file := z.files[name]
	if file == nil {
		return nil, bad("missing-part", name)
	}
	f, err := file.Open()
	if err != nil {
		return nil, bad("invalid-package", err.Error())
	}
	defer f.Close()
	data, err := io.ReadAll(io.LimitReader(f, int64(file.UncompressedSize64)+1))
	if err != nil || uint64(len(data)) != file.UncompressedSize64 {
		return nil, bad("invalid-package", name)
	}
	element, err := parseXML(data)
	if err == nil {
		z.elements[name] = element
	}
	return element, err
}

type relationship struct {
	id, kind, target string
	external         bool
}

func relationPart(owner string) string {
	if owner == "" {
		return "_rels/.rels"
	}
	return path.Join(path.Dir(owner), "_rels", path.Base(owner)+".rels")
}
func (z *archive) rels(owner string) (map[string]relationship, error) {
	name := relationPart(owner)
	result := map[string]relationship{}
	if z.files[name] == nil {
		return result, nil
	}
	root, err := z.element(name)
	if err != nil {
		return nil, err
	}
	if !root.is(pkg, "Relationships") {
		return nil, bad("invalid-relationships", name)
	}
	for _, n := range root.all(pkg, "Relationship") {
		id := n.attr("Id")
		if id == "" || result[id].id != "" {
			return nil, bad("invalid-relationships", name)
		}
		mode := n.attr("TargetMode")
		result[id] = relationship{id, n.attr("Type"), n.attr("Target"), mode != "" && mode != "Internal"}
	}
	return result, nil
}
func (z *archive) target(owner string, rels map[string]relationship, id, kind string) (string, error) {
	rel := rels[id]
	if id == "" || rel.external || rel.kind != r+"/"+kind {
		return "", bad("invalid-relationship", owner+":"+id)
	}
	u, err := url.Parse(rel.target)
	if err != nil || u.IsAbs() || u.Host != "" || u.RawQuery != "" || u.ForceQuery || u.Fragment != "" || u.Path == "" ||
		strings.ContainsAny(u.Path, "\\?#") || strings.IndexFunc(u.Path, func(c rune) bool { return c < 32 }) >= 0 {
		return "", bad("invalid-relationship-target", rel.target)
	}
	name := u.Path
	if !strings.HasPrefix(name, "/") {
		name = path.Join(path.Dir(owner), name)
	}
	name = strings.TrimPrefix(path.Clean(name), "/")
	if name == ".." || strings.HasPrefix(name, "../") {
		return "", bad("invalid-relationship-target", rel.target)
	}
	if z.files[name] == nil {
		return "", bad("missing-part", name)
	}
	return name, nil
}

type binding struct {
	key, slide string
	shape      *element
	groups     []*element
}
type inspection struct {
	*baseline
	scope    string
	bindings map[string]binding
}

func attached(z *archive, root *element, owner string, rels map[string]relationship) (*baseline, error) {
	var b *baseline
	for _, carrier := range root.child(p, "custDataLst").all(p, "custData") {
		target, err := z.target(owner, rels, carrier.attrNS(r, "id"), "customXml")
		if err != nil {
			return nil, err
		}
		node, err := z.element(target)
		if err != nil {
			return nil, err
		}
		if !node.is(ns, "baseline") {
			continue
		}
		if b != nil {
			return nil, bad("multiple-baselines", "")
		}
		if node.attr("version") != "1" || node.attr("encoding") != "base64" || len(node.children) != 0 {
			return nil, bad("unsupported-baseline-version", "")
		}
		data, err := decode(node.text)
		if err != nil {
			return nil, bad("invalid-baseline", err.Error())
		}
		if digest(data) != node.attr("sha256") {
			return nil, bad("baseline-digest-mismatch", "")
		}
		b, err = parseBaseline(data)
		if err != nil {
			return nil, err
		}
	}
	return b, nil
}

var shapes = map[string]string{"sp": "nvSpPr", "grpSp": "nvGrpSpPr", "graphicFrame": "nvGraphicFramePr", "cxnSp": "nvCxnSpPr", "pic": "nvPicPr"}

func (i *inspection) bind(z *archive, sheets map[[3]string]string, slide string, rels map[string]relationship, container *element, groups []*element) error {
	if container == nil {
		return bad("invalid-package", slide)
	}
	for _, shape := range container.children {
		propsName := shapes[shape.name.Local]
		if shape.name.Space != p || propsName == "" {
			continue
		}
		props := shape.child(p, propsName)
		ref := props.child(p, "nvPr").child(p, "custDataLst").child(p, "tags")
		if ref != nil {
			part, err := z.target(slide, rels, ref.attrNS(r, "id"), "tags")
			if err != nil {
				return err
			}
			root, err := z.element(part)
			if err != nil {
				return err
			}
			if !root.is(p, "tagLst") {
				return bad("invalid-package", part)
			}
			tags := map[string]string{}
			count := 0
			for _, tag := range root.all(p, "tag") {
				name := tag.attr("name")
				if strings.HasPrefix(name, "SCJSON_") {
					tags[name] = tag.attr("val")
					count++
				}
			}
			if count != 0 {
				key := tags["SCJSON_OBJECT"]
				if tags["SCJSON_INSTANCE"] != i.Instance {
					return bad("export-instance-mismatch", key)
				}
				if tags["SCJSON_BASELINE"] != i.digest {
					return bad("baseline-digest-mismatch", key)
				}
				if _, seen := i.bindings[key]; seen {
					return bad("duplicate-object", key)
				}
				expected := i.tags(key)
				if expected == nil {
					return bad("unknown-object", key)
				}
				if len(expected) != count || !maps.Equal(expected, tags) {
					return bad("object-identity-mismatch", key)
				}
				m := i.Objects[key]
				sheet := [3]string{m.Chart, m.View, m.Sheet}
				if prior := sheets[sheet]; prior != "" && prior != slide {
					return bad("split-sheet", m.Sheet)
				}
				sheets[sheet] = slide
				if props.child(p, "cNvPr").attr("id") == "" {
					return bad("missing-shape-id", key)
				}
				i.bindings[key] = binding{key, slide, shape, groups}
			}
		}
		if propsName == "nvGrpSpPr" {
			parents := append(slices.Clone(groups), shape)
			if err := i.bind(z, sheets, slide, rels, shape, parents); err != nil {
				return err
			}
		}
	}
	return nil
}
func inspect(data []byte, supplied *baseline, selected []string) (*inspection, error) {
	z, err := openArchive(data)
	if err != nil {
		return nil, err
	}
	office, err := z.rels("")
	if err != nil {
		return nil, err
	}
	id := ""
	for key, rel := range office {
		if rel.kind == r+"/officeDocument" {
			if id != "" {
				return nil, bad("missing-presentation", "")
			}
			id = key
		}
	}
	if id == "" {
		return nil, bad("missing-presentation", "")
	}
	owner, err := z.target("", office, id, "officeDocument")
	if err != nil {
		return nil, err
	}
	root, err := z.element(owner)
	if err != nil {
		return nil, err
	}
	if !root.is(p, "presentation") {
		return nil, bad("missing-presentation", owner)
	}
	rels, err := z.rels(owner)
	if err != nil {
		return nil, err
	}
	b, err := attached(z, root, owner, rels)
	if err != nil {
		return nil, err
	}
	if b != nil && supplied != nil && !bytes.Equal(b.data, supplied.data) {
		return nil, bad("baseline-digest-mismatch", "")
	}
	if b == nil {
		if supplied == nil || len(selected) == 0 {
			return nil, bad("matching-baseline-required", "")
		}
		b = supplied
	}
	result := &inspection{baseline: b, scope: b.Scope, bindings: map[string]binding{}}
	sheets := map[[3]string]string{}
	seen := map[string]bool{}
	for _, n := range root.child(p, "sldIdLst").all(p, "sldId") {
		slide, err := z.target(owner, rels, n.attrNS(r, "id"), "slide")
		if err != nil {
			return nil, err
		}
		if seen[slide] {
			return nil, bad("invalid-package", "duplicate slide part "+slide)
		}
		seen[slide] = true
		tree, err := z.element(slide)
		if err != nil {
			return nil, err
		}
		if !tree.is(p, "sld") {
			return nil, bad("invalid-package", slide)
		}
		slideRels, err := z.rels(slide)
		if err != nil {
			return nil, err
		}
		if err = result.bind(z, sheets, slide, slideRels, tree.child(p, "cSld").child(p, "spTree"), nil); err != nil {
			return nil, err
		}
	}
	requested := map[string]bool{}
	if len(selected) > 0 {
		result.scope = "selected"
		for _, key := range selected {
			if b.Objects[key].Chart == "" || slices.Contains(b.Omitted, key) {
				return nil, bad("requested-scope-mismatch", key)
			}
			requested[key] = true
		}
	} else {
		for key := range b.Objects {
			if !slices.Contains(b.Omitted, key) {
				requested[key] = true
			}
		}
	}
	for key := range result.bindings {
		if !requested[key] {
			return nil, bad("requested-scope-mismatch", key)
		}
	}
	for key := range requested {
		if _, ok := result.bindings[key]; !ok {
			return nil, bad("requested-scope-mismatch", key)
		}
	}
	return result, nil
}
