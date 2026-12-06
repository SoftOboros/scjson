package pptx

import (
	"encoding/json"
	"fmt"
	"maps"
	"math"
	"slices"
	"strconv"
	"strings"
)

const chartID = "CHART"
const tableKey = "pptx_table_layout"
const drawingKey = "transition_drawing"

type point [2]float64
type box [4]float64
type command struct {
	name       string
	pointNames []string
	points     []point
}
type grid struct {
	rows            [][]string
	widths, heights []float64
}
type mark struct {
	key, role, caption, fill, pair string
	host, observed                 object
	bounds                         box
	rotation                       float64
	target                         *sheet
	grid                           *grid
	route                          []command
}
type sheet struct {
	id, view, title string
	marks           []mark
}
type state struct {
	id, key, kind  string
	scope          []string
	node           object
	origin         point
	coordinateText [2]string
	axes           []string
	page, detail   *sheet
}
type plan struct {
	title       string
	pages       []*sheet
	states      []*state
	pairs       map[string][]string
	diagnostics []string
}

var stateKinds = []string{"state", "parallel", "final", "history"}
var axes = [2]string{"x", "y"}
var frameSize = point{1168, 606}
var stateSize = point{178, 64}
var tableWidths = []float64{76, 186, 68, 68, 135, 158, 181}

func float(v any) (float64, bool) {
	var f float64
	var err error
	switch x := v.(type) {
	case json.Number:
		f, err = x.Float64()
	case string:
		f, err = strconv.ParseFloat(strings.TrimSpace(x), 64)
	case float64:
		f = x
	case int:
		f = float64(x)
	default:
		return 0, false
	}
	return f, err == nil && !math.IsNaN(f) && math.Abs(f) < 1e10
}
func number(v any, fallback float64) float64 {
	if x, ok := float(v); ok {
		return x
	}
	return fallback
}
func positive(v any, fallback float64) float64 {
	if x, ok := float(v); ok && x > 0 {
		return x
	}
	return fallback
}
func decimal(f float64) string {
	if f == 0 {
		return "0"
	}
	return strconv.FormatFloat(f, 'f', -1, 64)
}
func position(v any, fallback point) point {
	if x, ok := float(obj(v)["x"]); ok {
		if y, ok := float(obj(v)["y"]); ok {
			return point{x, y}
		}
	}
	return fallback
}
func xy(pt point) object        { return object{"x": pt[0], "y": pt[1]} }
func bounds(pt, size point) box { return box{pt[0], pt[1], size[0], size[1]} }

func extension(v any) object {
	if s, ok := v.(string); ok {
		m, _ := jsonObject([]byte(s))
		return m
	}
	return obj(v)
}
func attributes(node object) object { return obj(node["other_attributes"]) }
func ensure(node object, key string) object {
	if m := obj(node[key]); m != nil {
		return m
	}
	m := object{}
	node[key] = m
	return m
}
func aliases(axis string) []string {
	upper := strings.ToUpper(axis)
	return []string{"position_" + axis, "POSITION_" + upper, "position" + upper, "pos_" + axis, "pos" + upper}
}

type coordinate struct {
	spelling string
	original any
}

func coordinates(attrs object, axis string) (any, []coordinate, error) {
	var matches []coordinate
	for _, key := range aliases(axis) {
		if v, ok := attrs[key]; ok {
			matches = append(matches, coordinate{key, v})
		}
	}
	if legacy, ok := attrs["position"]; ok {
		switch v := legacy.(type) {
		case object:
			matches = append(matches, coordinate{"position", v[axis]})
		case string:
			values := strings.Split(v, ",")
			if len(values) != 2 {
				return nil, nil, bad("invalid-state-position", axis)
			}
			idx := 0
			if axis == "y" {
				idx = 1
			}
			matches = append(matches, coordinate{"position", values[idx]})
		default:
			return nil, nil, bad("invalid-state-position", axis)
		}
	}
	var first any
	for i, match := range matches {
		if _, ok := float(match.original); !ok {
			return nil, nil, bad("invalid-state-position", axis)
		}
		if i == 0 {
			first = match.original
		} else if !sameDecimal(match.original, first) {
			return nil, nil, bad("conflicting-state-position", axis)
		}
	}
	return first, matches, nil
}
func newSheet(id, view, title string) *sheet {
	frame := mark{key: "FRAME-" + id, role: "FRAME", host: object{"frame": id},
		observed: object{"kind": "frame", "dimensions": frameSize}, bounds: bounds(point{}, frameSize)}
	return &sheet{id, view, title, []mark{frame}}
}
func observe(kind string, origin, size point, caption string) object {
	return object{"kind": kind, "values": object{"origin": xy(origin), "size": size, "caption": caption}}
}

type child struct {
	key   string
	index int
	node  object
}

func children(node object) ([]child, error) {
	order := node["state_order"]
	if order == nil {
		order = node["region_order"]
	}
	used := map[string]int{}
	var out []child
	for _, item := range arr(order) {
		kind := str(item)
		ordinal := used[kind]
		entries := arr(node[kind])
		if !slices.Contains(stateKinds, kind) || ordinal >= len(entries) {
			return nil, bad("invalid-structural-order", kind)
		}
		out = append(out, child{kind, ordinal, obj(entries[ordinal])})
		used[kind]++
	}
	for _, kind := range stateKinds {
		entries := arr(node[kind])
		for idx := used[kind]; idx < len(entries); idx++ {
			out = append(out, child{kind, idx, obj(entries[idx])})
		}
	}
	return out, nil
}
func (d *plan) index(node object, scope []string) (*sheet, error) {
	entries, err := children(node)
	if err != nil {
		return nil, err
	}
	if len(entries) == 0 && len(scope) > 0 {
		return nil, nil
	}
	chapter := "Overview"
	if len(scope) > 0 {
		chapter = strings.Join(scope, " / ")
	}
	var first *sheet
	var indexed []*state
	for chunk := 0; chunk < max(1, len(entries)); chunk += 8 {
		page := newSheet(fmt.Sprintf("B-%03d", len(d.pages)+1), "BUBBLE", d.title+" · "+chapter)
		if first == nil {
			first = page
		}
		d.pages = append(d.pages, page)
		for offset, entry := range entries[chunk:min(chunk+8, len(entries))] {
			id := str(entry.node["id"])
			label := id
			if label == "" {
				label = fmt.Sprintf("@%s:%d", entry.key, entry.index)
			}
			state := &state{id: id, key: fmt.Sprintf("S%04d", len(d.states)+1), kind: entry.key,
				scope: append(slices.Clone(scope), label), node: entry.node, page: page,
				origin: point{258 + float64(offset%3)*244, 74 + float64(offset/3)*160}}
			for i, axis := range axes {
				saved, _, err := coordinates(attributes(entry.node), axis)
				if err != nil {
					d.diagnostics = append(d.diagnostics, label+": "+err.Error())
					continue
				}
				state.axes = append(state.axes, axis)
				state.origin[i] = number(saved, state.origin[i])
				state.coordinateText[i] = decimal(state.origin[i])
				if saved != nil {
					state.coordinateText[i] = strings.TrimSpace(fmt.Sprint(saved))
				}
			}
			d.states = append(d.states, state)
			indexed = append(indexed, state)
		}
	}
	for _, s := range indexed {
		s.detail, err = d.index(s.node, s.scope)
		if err != nil {
			return nil, err
		}
	}
	return first, nil
}
func (s *state) caption() string { return s.scope[len(s.scope)-1] }
func (s *state) parent() any {
	if len(s.scope) < 2 {
		return nil
	}
	return s.scope[len(s.scope)-2]
}
func (d *plan) lookup(id string) *state {
	var selected *state
	for _, s := range d.states {
		if s.id != id {
			continue
		}
		if selected != nil {
			return nil
		}
		selected = s
	}
	return selected
}
func event(branch object) string {
	if value := str(branch["event"]); value != "" {
		return value
	}
	return "Automatic"
}
func invokeSrc(inv object) string {
	if src := str(inv["src"]); src != "" {
		return src
	}
	if src := str(inv["srcexpr"]); src != "" {
		return src
	}
	return "(inline or host supplied)"
}
func branchHost(s *state, ordinal, index int, id string) object {
	return object{"source": s.scope, "transition": ordinal, "target": index, "target_id": id}
}
func directional(host object, direction string) object {
	h := maps.Clone(host)
	h["direction"] = direction
	return h
}
func (d *plan) pair(key string, from, to *sheet, source, destination string, host, authored, sheets object, editable bool) [2]mark {
	out := makeTag(key, "OUTPUT", "outgoing", "To "+destination, from, to, host, authored, sheets, editable)
	in := makeTag(key, "INPUT", "incoming", "From "+source, to, from, host, authored, sheets, editable)
	d.pairs[key] = []string{out.key, in.key}
	from.marks = append(from.marks, out)
	to.marks = append(to.marks, in)
	return [2]mark{out, in}
}
func makeTag(key, role, direction, caption string, page, peer *sheet, host, authored, sheets object, editable bool) mark {
	count := 0
	for _, m := range page.marks {
		if m.role == role {
			count++
		}
	}
	x := 1010 + float64(count/16)*148
	if role == "INPUT" {
		x = 10 - float64(count/16)*148
	}
	if page.view == "TABULAR" {
		x = 880
		if role == "INPUT" {
			x = 1025
		}
	}
	y := 20 + float64(count%16)*36
	tag := obj(obj(authored[direction])["tag"])
	origin := position(tag["origin"], point{x, y})
	size := point{positive(tag["width"], 142), positive(tag["height"], 30)}
	rotation := number(tag["rotation"], 0)
	kind := "caption"
	if editable {
		kind = "tag"
	}
	observed := observe(kind, origin, size, caption)
	obj(observed["values"])["rotation"] = rotation
	if editable {
		observed["seed"] = object{"sheets": sheets, "geometry": object{"origin": xy(origin), "width": size[0], "height": size[1], "rotation": rotation}}
	}
	return mark{key: role + "-" + key, role: role, caption: caption, fill: "E6F1FB", pair: key,
		host: directional(host, direction), observed: observed, bounds: bounds(origin, size), rotation: rotation, target: peer}
}
func tagAnchor(tag mark, right bool) point {
	x, y, w, h := tag.bounds[0], tag.bounds[1], tag.bounds[2], tag.bounds[3]
	distance := -w / 2
	if right {
		distance = w / 2
	}
	angle := tag.rotation * math.Pi / 180
	return point{x + w/2 + math.Cos(angle)*distance, y + h/2 + math.Sin(angle)*distance}
}
func captionMark(key, caption string, origin point, host object) mark {
	size := point{min(285, max(95, float64(len([]rune(caption)))*7.5)), 34}
	return mark{key: key, role: "LABEL", caption: caption, host: host, observed: observe("caption", origin, size, caption), bounds: bounds(origin, size)}
}
func straight(start, end point) object {
	return object{"from": "free", "to": "free", "start": xy(start),
		"segments": []any{object{"kind": "line", "end": xy(end)}}}
}
func loop(origin point) object {
	x, y := origin[0], origin[1]
	return object{"from": "free", "to": "free", "start": xy(point{x + 132, y}),
		"segments": []any{object{"kind": "cubic", "first": xy(point{x + 184, y - 86}), "second": xy(point{x + 20, y - 86}), "end": xy(point{x + 72, y})}}}
}
func routeCommands(route object) ([]command, error) {
	start := position(route["start"], point{math.NaN(), 0})
	if math.IsNaN(start[0]) || len(arr(route["segments"])) == 0 {
		return nil, bad("invalid-route", "missing starting point or segments")
	}
	out := []command{{"moveTo", []string{"start"}, []point{start}}}
	for _, v := range arr(route["segments"]) {
		branch := obj(v)
		names := []string{"end"}
		name := "lnTo"
		switch branch["kind"] {
		case "line":
		case "cubic":
			name = "cubicBezTo"
			names = []string{"first", "second", "end"}
		default:
			return nil, bad("invalid-route", "unsupported segment")
		}
		cmd := command{name: name, pointNames: names}
		for _, key := range names {
			pt := position(branch[key], point{math.NaN(), 0})
			if math.IsNaN(pt[0]) {
				return nil, bad("invalid-route", key)
			}
			cmd.points = append(cmd.points, pt)
		}
		out = append(out, cmd)
	}
	return out, nil
}
func addRoute(page *sheet, key, direction string, host, sheets, half, fallback object, caption string, editable bool) error {
	route := obj(half["path"])
	if route == nil {
		route = fallback
	}
	commands, err := routeCommands(route)
	if err != nil {
		return err
	}
	minX, minY, maxX, maxY := math.Inf(1), math.Inf(1), math.Inf(-1), math.Inf(-1)
	points := object{}
	kinds := []string{}
	for index, cmd := range commands {
		kinds = append(kinds, cmd.name)
		for j, pt := range cmd.points {
			minX, minY = min(minX, pt[0]), min(minY, pt[1])
			maxX, maxY = max(maxX, pt[0]), max(maxY, pt[1])
			prefix := cmd.pointNames[j]
			if index > 0 {
				prefix = fmt.Sprintf("%d.%s", index-1, prefix)
			}
			points[prefix+".x"], points[prefix+".y"] = pt[0], pt[1]
		}
	}
	key = page.id + "-" + key + "-" + strings.ToUpper(direction)
	kind := "route"
	if !editable {
		kind = "caption"
	}
	h := directional(host, direction)
	page.marks = append(page.marks, mark{key: "PATH-" + key, role: "ROUTE", host: h,
		observed: object{"kind": kind, "values": object{"commands": kinds, "points": points}, "seed": object{"sheets": sheets, "geometry": route}},
		route:    commands, bounds: box{minX, minY, max(1, maxX-minX), max(1, maxY-minY)}})
	if caption != "" {
		location := position(half["label"], point{(minX+maxX)/2 - 42, (minY+maxY)/2 - 30})
		label := captionMark("LABEL-"+key, caption, location, h)
		if editable {
			label.observed["kind"] = "label"
			label.observed["seed"] = object{"sheets": sheets, "geometry": xy(location)}
		}
		page.marks = append(page.marks, label)
	}
	return nil
}
func stateFill(kind string) string {
	switch kind {
	case "final":
		return "BCECD9"
	case "parallel":
		return "E1DDF9"
	case "history":
		return "FFF0DD"
	default:
		return "DCEAFF"
	}
}
func (d *plan) bubbles() error {
	for _, s := range d.states {
		for ordinal, record := range arr(s.node["transition"]) {
			transition := obj(record)
			targets := arr(transition["target"])
			if len(targets) == 0 {
				s.page.marks = append(s.page.marks, captionMark(fmt.Sprintf("STAY-%s-%d", s.key, ordinal), event(transition)+" · stays in source",
					point{s.origin[0], s.origin[1] + stateSize[1] + float64(ordinal)*19}, object{"state": s.scope, "transition": ordinal}))
				continue
			}
			saved := extension(attributes(transition)[drawingKey])
			for index, v := range targets {
				targetID := str(v)
				dst := d.lookup(targetID)
				if dst == nil {
					d.diagnostics = append(d.diagnostics, "Missing or ambiguous transition target "+targetID+".")
					continue
				}
				var authored object
				for _, b := range arr(saved["branches"]) {
					if str(obj(b)["target"]) == targetID {
						authored = obj(b)
						break
					}
				}
				label := event(transition)
				if guard := str(transition["cond"]); guard != "" {
					label += " [" + guard + "]"
				}
				host := branchHost(s, ordinal, index, targetID)
				key := fmt.Sprintf("%s-%d-%d", s.key, ordinal, index)
				sourcePoint := point{s.origin[0] + stateSize[0], s.origin[1] + stateSize[1]/2}
				destPoint := point{dst.origin[0], dst.origin[1] + stateSize[1]/2}
				count := 0
				for _, target := range targets {
					if str(target) == targetID {
						count++
					}
				}
				editable := count == 1
				if s.page == dst.page {
					fallback := straight(sourcePoint, destPoint)
					if s == dst {
						fallback = loop(s.origin)
					}
					if err := addRoute(s.page, key, "local", host, object{"local": s.parent()}, obj(authored["local"]), fallback, label, editable); err != nil {
						return err
					}
				} else {
					sheets := object{"outgoing": s.parent(), "incoming": dst.parent()}
					paired := d.pair("P-B-"+key, s.page, dst.page, s.caption(), dst.caption(), host, authored, sheets, editable)
					if err := addRoute(s.page, key, "outgoing", host, sheets, obj(authored["outgoing"]), straight(sourcePoint, tagAnchor(paired[0], false)), label, editable); err != nil {
						return err
					}
					if err := addRoute(dst.page, key, "incoming", host, sheets, obj(authored["incoming"]), straight(tagAnchor(paired[1], true), destPoint), "", editable); err != nil {
						return err
					}
				}
			}
		}
		for index, v := range arr(s.node["invoke"]) {
			s.page.marks = append(s.page.marks, captionMark(fmt.Sprintf("INVOKE-%s-%d", s.key, index), "Invoke · "+invokeSrc(obj(v)),
				point{s.origin[0], s.origin[1] + stateSize[1] + 19 + float64(index)*20}, object{"state": s.scope, "invoke": index}))
		}
		observed := observe("state", s.origin, stateSize, s.caption())
		obj(observed["values"])["axes"] = s.axes
		s.page.marks = append(s.page.marks, mark{key: s.key, role: "STATE", caption: s.caption(), fill: stateFill(s.kind),
			host: object{"state": s.scope}, observed: observed, bounds: bounds(s.origin, stateSize), target: s.detail})
	}
	return nil
}

type row struct {
	cells        []string
	state        *state
	transition   int
	isTransition bool
}
type rowPlacement struct {
	page *sheet
	row  row
}

func (d *plan) tables(root object) {
	var rows []row
	for _, s := range d.states {
		label := strings.Join(s.scope, " / ")
		rows = append(rows, row{cells: []string{s.key, label, s.coordinateText[0], s.coordinateText[1], s.kind, "", ""}, state: s})
		for ordinal, t := range arr(s.node["transition"]) {
			transition := obj(t)
			var targets []string
			for _, target := range arr(transition["target"]) {
				targets = append(targets, str(target))
			}
			targetText := "Stays in source"
			if len(targets) > 0 {
				targetText = strings.Join(targets, ", ")
			}
			rows = append(rows, row{[]string{fmt.Sprintf("T-%s-%03d", s.key, ordinal+1), label, "", "", event(transition), str(transition["cond"]), targetText}, s, ordinal, true})
		}
		for ordinal, item := range arr(s.node["invoke"]) {
			rows = append(rows, row{cells: []string{fmt.Sprintf("I-%s-%03d", s.key, ordinal+1), label, "", "", "Invoke", "", invokeSrc(obj(item))}})
		}
	}
	layout := obj(extension(attributes(root)[tableKey])["tables"])
	lookup := map[*state]*sheet{}
	var transitions []rowPlacement
	for start := 0; start < max(1, len(rows)); start += 12 {
		idx := start/12 + 1
		id := fmt.Sprintf("T-%03d", idx)
		page := newSheet(id, "TABULAR", fmt.Sprintf("%s · Transition table %d", d.title, idx))
		d.pages = append(d.pages, page)
		g := &grid{rows: [][]string{{"ID", "State / source", "X", "Y", "Event / kind", "Guard", "Target / invoke"}}, widths: slices.Clone(tableWidths)}
		coordinateCells := []any{}
		captions := object{}
		for _, row := range rows[start:min(start+12, len(rows))] {
			id := row.cells[0]
			fixed := object{}
			for col, text := range row.cells {
				if col > 0 {
					fixed[strconv.Itoa(col)] = text
				}
			}
			if row.isTransition {
				transitions = append(transitions, rowPlacement{page, row})
			} else if row.state != nil {
				lookup[row.state] = page
				for i, axis := range axes {
					if !slices.Contains(row.state.axes, axis) {
						continue
					}
					col := i + 2
					coordinateCells = append(coordinateCells, object{"row": id, "column": col, "axis": axis, "state": row.state.scope, "baseline": row.cells[col]})
					delete(fixed, strconv.Itoa(col))
				}
			}
			captions[id] = fixed
			g.rows = append(g.rows, row.cells)
		}
		stored := obj(layout[id])
		order := arr(stored["row_order"])
		if len(order) == len(g.rows) {
			index := map[string]int{}
			for idx, v := range order {
				index[str(v)] = idx
			}
			valid := len(index) == len(g.rows)
			for _, row := range g.rows {
				if _, ok := index[row[0]]; !ok {
					valid = false
				}
			}
			if valid {
				slices.SortStableFunc(g.rows, func(a, b []string) int { return index[a[0]] - index[b[0]] })
			}
		}
		columns := arr(stored["column_widths"])
		if len(columns) == len(g.widths) {
			for i, w := range columns {
				g.widths[i] = positive(w, g.widths[i])
			}
		}
		heights := object{}
		ids := []string{}
		for _, row := range g.rows {
			h := 44.0
			if row[0] == "ID" {
				h = 34
			}
			height := positive(obj(stored["row_heights"])[row[0]], h)
			heights[row[0]] = height
			g.heights = append(g.heights, height)
			ids = append(ids, row[0])
		}
		origin := position(stored["origin"], point{})
		page.marks = append(page.marks, mark{key: "GRID-" + id, role: "TABLE", host: object{"table": id}, grid: g, bounds: bounds(origin, point{sum(g.widths), sum(g.heights)}),
			observed: object{"kind": "table", "values": object{"origin": xy(origin), "column_widths": g.widths, "row_order": ids, "row_heights": heights}, "coordinate_cells": coordinateCells, "captions": captions}})
	}
	for _, entry := range transitions {
		source := entry.row.state
		ordinal := entry.row.transition
		t := obj(arr(source.node["transition"])[ordinal])
		for index, v := range arr(t["target"]) {
			targetID := str(v)
			dst := d.lookup(targetID)
			if dst != nil && lookup[dst] != entry.page {
				key := fmt.Sprintf("P-T-%s-%d-%d", source.key, ordinal, index)
				d.pair(key, entry.page, lookup[dst], source.caption(), dst.caption(), branchHost(source, ordinal, index, targetID), nil, nil, false)
			}
		}
	}
}
func sum(values []float64) float64 {
	var s float64
	for _, v := range values {
		s += v
	}
	return s
}
