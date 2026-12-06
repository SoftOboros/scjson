package pptx

import (
	"encoding/json"
	"fmt"
	"math"
	"math/big"
	"regexp"
	"slices"
	"strconv"
	"strings"
)

const tolerance = 0.01 / 0.75

var decimalSyntax = regexp.MustCompile("^[+-]?(?:[0-9]+(?:\\.[0-9]*)?|\\.[0-9]+)(?:[eE][+-]?[0-9]{1,3})?$")

func exactDecimal(v any) (*big.Rat, bool) {
	if _, ok := float(v); !ok {
		return nil, false
	}
	text := strings.TrimSpace(fmt.Sprint(v))
	if !decimalSyntax.MatchString(text) {
		return nil, false
	}
	return new(big.Rat).SetString(text)
}
func sameDecimal(a, b any) bool {
	x, ok := exactDecimal(a)
	y, valid := exactDecimal(b)
	return ok && valid && x.Cmp(y) == 0
}
func plainDecimal(v any) (string, error) {
	q, ok := exactDecimal(v)
	if !ok {
		return "", bad("invalid-number", fmt.Sprint(v))
	}
	text := strings.TrimSpace(fmt.Sprint(v))
	mantissa, exponent, hasExponent := strings.Cut(strings.ToLower(text), "e")
	power := 0
	if hasExponent {
		power, _ = strconv.Atoi(exponent)
	}
	places := max(0, len(strings.TrimPrefix(mantissa[strings.Index(mantissa+".", "."):], "."))-power)
	formatted := q.FloatString(places)
	if strings.Contains(formatted, ".") {
		formatted = strings.TrimRight(strings.TrimRight(formatted, "0"), ".")
	}
	return formatted, nil
}

type matrix [6]float64

var identity = matrix{1, 0, 0, 1, 0, 0}

func (l matrix) then(r matrix) matrix {
	a, b, c, d, x, y := l[0], l[1], l[2], l[3], l[4], l[5]
	e, f, g, h, u, v := r[0], r[1], r[2], r[3], r[4], r[5]
	return matrix{a*e + c*f, b*e + d*f, a*g + c*h, b*g + d*h, a*u + c*v + x, b*u + d*v + y}
}
func (m matrix) inverse() (matrix, error) {
	a, b, c, d, x, y := m[0], m[1], m[2], m[3], m[4], m[5]
	det := a*d - b*c
	if math.Abs(det) < 1e-12 {
		return matrix{}, bad("singular-sheet-frame", "")
	}
	return matrix{d / det, -b / det, -c / det, a / det, (c*y - d*x) / det, (b*x - a*y) / det}, nil
}
func (m matrix) apply(z point) point {
	return point{m[0]*z[0] + m[2]*z[1] + m[4], m[1]*z[0] + m[3]*z[1] + m[5]}
}
func intAttr(n *element, name string) (float64, error) {
	parsed, err := strconv.ParseInt(n.attr(name), 10, 64)
	if err != nil {
		return 0, bad("invalid-native-integer", name)
	}
	return float64(parsed), nil
}
func emuPair(n *element, child, x, y string) (point, error) {
	elem := n.child(a, child)
	first, err := intAttr(elem, x)
	if err != nil {
		return point{}, err
	}
	second, err := intAttr(elem, y)
	return point{first / emuPerPixel, second / emuPerPixel}, err
}
func transform(n *element, group bool) (matrix, point, error) {
	xfrm := n.child(p, "xfrm")
	if xfrm == nil {
		xfrm = n.child(p, "spPr").child(a, "xfrm")
	}
	if xfrm == nil {
		xfrm = n.child(p, "grpSpPr").child(a, "xfrm")
	}
	if xfrm == nil {
		return matrix{}, point{}, bad("missing-native-transform", "")
	}
	origin, err := emuPair(xfrm, "off", "x", "y")
	if err != nil {
		return matrix{}, point{}, err
	}
	size, err := emuPair(xfrm, "ext", "cx", "cy")
	if err != nil {
		return matrix{}, point{}, err
	}
	x, y, w, h := origin[0], origin[1], size[0], size[1]
	var rot float64
	if xfrm.attr("rot") != "" {
		rot, err = intAttr(xfrm, "rot")
		if err != nil {
			return matrix{}, point{}, err
		}
	}
	sin, cos := math.Sincos(rot * math.Pi / (60000 * 180))
	ha, va := 1.0, 1.0
	if flip := xfrm.attr("flipH"); flip == "1" || flip == "true" {
		ha = -1
	}
	if flip := xfrm.attr("flipV"); flip == "1" || flip == "true" {
		va = -1
	}
	m := matrix{cos * ha, sin * ha, -sin * va, cos * va, 0, 0}
	m[4], m[5] = x+w/2-(m[0]*w+m[2]*h)/2, y+h/2-(m[1]*w+m[3]*h)/2
	if group {
		internal, err := emuPair(xfrm, "chOff", "x", "y")
		if err != nil {
			return matrix{}, point{}, err
		}
		extent, err := emuPair(xfrm, "chExt", "cx", "cy")
		if err != nil {
			return matrix{}, point{}, err
		}
		if min(extent[0], extent[1], w, h) <= 0 {
			return matrix{}, point{}, bad("singular-enclosing-group", "")
		}
		sx, sy := w/extent[0], h/extent[1]
		m = m.then(matrix{sx, 0, 0, sy, -internal[0] * sx, -internal[1] * sy})
	}
	return m, size, nil
}
func (b binding) transform() (matrix, point, error) {
	groups := identity
	for _, parent := range b.groups {
		m, _, err := transform(parent, true)
		if err != nil {
			return matrix{}, point{}, err
		}
		groups = groups.then(m)
	}
	m, size, err := transform(b.shape, false)
	return groups.then(m), size, err
}
func (b binding) frame(dimensions []any) (matrix, error) {
	m, size, err := b.transform()
	if err != nil {
		return matrix{}, err
	}
	if len(dimensions) != 2 {
		return matrix{}, bad("invalid-sheet-dimensions", "")
	}
	w, h := number(dimensions[0], 0), number(dimensions[1], 0)
	if min(w, h, size[0], size[1]) <= 0 {
		return matrix{}, bad("singular-sheet-frame", "")
	}
	return m.then(matrix{size[0] / w, 0, 0, size[1] / h, 0, 0}).inverse()
}
func round(value float64) float64 { return math.RoundToEven(value*1e8) / 1e8 }
func textContent(root *element) string {
	var b strings.Builder
	var walk func(*element)
	walk = func(n *element) {
		if n == nil {
			return
		}
		if n.is(a, "t") {
			b.WriteString(n.text)
		}
		for _, child := range n.children {
			walk(child)
		}
	}
	walk(root)
	return b.String()
}
func find(root *element, space, name string) []*element {
	var out []*element
	var walk func(*element)
	walk = func(n *element) {
		if n == nil {
			return
		}
		if n.is(space, name) {
			out = append(out, n)
		}
		for _, child := range n.children {
			walk(child)
		}
	}
	walk(root)
	return out
}

type field struct {
	Chart string `json:"chart"`
	Kind  string `json:"kind"`
	Owner []any  `json:"owner"`
	Name  string `json:"name"`
}
type observation struct {
	field           field
	value, baseline any
	physical        bool
}

func scopeValues(v any) []any { return arr(v) }
func branchOwner(host object) []any {
	return []any{host["source"], host["transition"], host["target"], host["target_id"], host["direction"]}
}
func (f field) key() string {
	key, _ := json.Marshal(f)
	return string(key)
}
func (f field) description() string { return f.Chart + " " + f.Kind + " " + f.Name }
func observeNative(record descriptor, observed object, binding binding, frame matrix) ([]observation, []string, error) {
	kind := str(observed["kind"])
	host, baseline := record.Host, obj(observed["values"])
	var issues []string
	if raw, exists := baseline["caption"]; exists && textContent(binding.shape) != str(raw) {
		issues = append(issues, "Chart-derived caption changed.")
	}
	if kind == "caption" {
		return nil, issues, nil
	}
	transform, size, err := binding.transform()
	if err != nil {
		return nil, issues, err
	}
	transform = frame.then(transform)
	if kind == "route" {
		edits, err := readRoute(record.Chart, host, baseline, binding.shape, transform, size)
		return edits, issues, err
	}
	sx, sy := math.Hypot(transform[0], transform[1]), math.Hypot(transform[2], transform[3])
	angle := number(baseline["rotation"], 0) * math.Pi / 180
	sine, cosine := math.Sincos(angle)
	if min(sx, sy) <= 0 || max(math.Abs(transform[0]/sx-cosine), math.Abs(transform[1]/sx-sine),
		math.Abs(transform[2]/sy+sine), math.Abs(transform[3]/sy-cosine)) > 1e-6 {
		return nil, issues, bad("The object changes orientation relative to its sheet.", "")
	}
	center := transform.apply(point{size[0] / 2, size[1] / 2})
	origin := point{round(center[0] - size[0]*sx/2), round(center[1] - size[1]*sy/2)}
	if sizeRecord, exists := baseline["size"]; exists && different([]any{round(size[0] * sx), round(size[1] * sy)}, sizeRecord, true) {
		return nil, issues, bad("The object changes size relative to its sheet.", "")
	}
	keys := axes[:]
	var owner []any
	switch kind {
	case "table":
		edits, diagnostics, err := readTable(record.Chart, host, observed, binding.shape, transform, origin)
		return edits, append(issues, diagnostics...), err
	case "state":
		owner = scopeValues(host["state"])
		if raw, defined := baseline["axes"]; defined {
			keys = nil
			for _, axis := range arr(raw) {
				keys = append(keys, str(axis))
			}
		}
	case "tag", "label":
		owner = branchOwner(host)
	default:
		return nil, issues, bad("unsupported-editable-object", kind)
	}
	out := []observation{}
	for _, key := range keys {
		if !slices.Contains(axes[:], key) {
			return nil, issues, bad("invalid-layout-axis", key)
		}
		out = append(out, observation{field{record.Chart, kind, owner, key}, xy(origin)[key], obj(baseline["origin"])[key], true})
	}
	return out, issues, nil
}

var routePointNames = map[string][]string{"moveTo": {"start"}, "lnTo": {"end"}, "cubicBezTo": {"first", "second", "end"}}

func readRoute(chart string, host, baseline object, shape *element, frame matrix, size point) ([]observation, error) {
	paths := find(shape, a, "path")
	if len(paths) != 1 {
		return nil, bad("Expected one editable freeform path.", "")
	}
	path := paths[0]
	w, err := intAttr(path, "w")
	if err != nil {
		return nil, err
	}
	h, err := intAttr(path, "h")
	if err != nil {
		return nil, err
	}
	if min(w, h) <= 0 {
		return nil, bad("Invalid freeform coordinate extent.", "")
	}
	commands := arr(baseline["commands"])
	original := obj(baseline["points"])
	if len(commands) != len(path.children) {
		return nil, bad("The route changes its segment sequence.", "")
	}
	out := []observation{}
	owner := branchOwner(host)
	for i, n := range path.children {
		name := n.name.Local
		points := n.all(a, "pt")
		positions := routePointNames[name]
		if n.name.Space != a || str(commands[i]) != name || len(positions) == 0 || len(points) != len(positions) || (i == 0) != (name == "moveTo") {
			return nil, bad("The route changes its segment sequence.", "")
		}
		for j, pt := range points {
			x, err := intAttr(pt, "x")
			if err != nil {
				return nil, err
			}
			y, err := intAttr(pt, "y")
			if err != nil {
				return nil, err
			}
			local := frame.apply(point{x * size[0] / w, y * size[1] / h})
			key := positions[j]
			if i > 0 {
				key = fmt.Sprintf("%d.%s", i-1, key)
			}
			for idx, axis := range axes {
				name := key + "." + axis
				value, exists := original[name]
				if !exists {
					return nil, bad("The route changes its segment sequence.", "")
				}
				out = append(out, observation{field{chart, "route", owner, name}, round(local[idx]), value, true})
			}
		}
	}
	if len(out) != len(original) {
		return nil, bad("The route changes its segment sequence.", "")
	}
	return out, nil
}
func readTable(chart string, host, observed object, shape *element, frame matrix, origin point) ([]observation, []string, error) {
	values := obj(observed["values"])
	tables := find(shape, a, "tbl")
	if len(tables) != 1 {
		return nil, nil, bad("Expected one editable native table.", "")
	}
	table := tables[0]
	var widths []any
	for _, col := range table.child(a, "tblGrid").all(a, "gridCol") {
		w, err := intAttr(col, "w")
		if err != nil {
			return nil, nil, err
		}
		widths = append(widths, round(w/emuPerPixel*frame[0]))
	}
	if len(widths) == 0 || len(widths) != len(arr(values["column_widths"])) {
		return nil, nil, bad("The native table no longer covers the reviewed columns.", "")
	}
	heights, rows := object{}, map[string][]*element{}
	order := []any{}
	for _, row := range table.all(a, "tr") {
		cells := row.all(a, "tc")
		if len(cells) != len(widths) {
			return nil, nil, bad("Unexpected native table cell count.", "")
		}
		key := strings.TrimSpace(textContent(cells[0]))
		if key == "" || rows[key] != nil {
			return nil, nil, bad("Missing or duplicate native table row identity.", "")
		}
		h, err := intAttr(row, "h")
		if err != nil {
			return nil, nil, err
		}
		rows[key] = cells
		heights[key] = round(h / emuPerPixel * frame[3])
		order = append(order, key)
	}
	baselineOrder := arr(values["row_order"])
	if len(baselineOrder) != len(order) {
		return nil, nil, bad("The native table no longer covers the reviewed rows.", "")
	}
	for _, key := range baselineOrder {
		if rows[str(key)] == nil {
			return nil, nil, bad("The native table no longer covers the reviewed rows.", "")
		}
	}
	var diagnostics []string
	captions := obj(observed["captions"])
	for _, row := range keys(captions) {
		for column, want := range obj(captions[row]) {
			index, err := strconv.Atoi(column)
			if err != nil || index < 0 || index >= len(rows[row]) {
				return nil, nil, bad("invalid-table-caption", row)
			}
			if textContent(rows[row][index]) != str(want) {
				diagnostics = append(diagnostics, "Chart-derived table text changed in "+row+".")
				break
			}
		}
	}
	tableOwner := []any{host["table"]}
	output := []observation{
		{field{chart, "table", tableOwner, "origin"}, xy(origin), values["origin"], true},
		{field{chart, "table", tableOwner, "column_widths"}, widths, values["column_widths"], true},
		{field{chart, "table", tableOwner, "row_heights"}, heights, values["row_heights"], true},
		{field{chart, "table", tableOwner, "row_order"}, order, values["row_order"], false},
	}
	for _, raw := range arr(observed["coordinate_cells"]) {
		cell := obj(raw)
		row, axis := str(cell["row"]), str(cell["axis"])
		column, ok := ordinal(cell["column"])
		if !ok || column < 1 || column >= len(rows[row]) || !slices.Contains(axes[:], axis) {
			return nil, nil, bad("Invalid coordinate cell mapping.", "")
		}
		content, err := plainDecimal(textContent(rows[row][column]))
		if err != nil {
			diagnostics = append(diagnostics, fmt.Sprintf("Invalid %s coordinate in row %s.", axis, row))
			continue
		}
		old, err := plainDecimal(cell["baseline"])
		if err != nil {
			return nil, nil, err
		}
		output = append(output, observation{field{chart, "state", scopeValues(cell["state"]), axis}, json.Number(content), json.Number(old), false})
	}
	return output, diagnostics, nil
}
