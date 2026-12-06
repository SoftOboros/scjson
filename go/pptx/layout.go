package pptx

import (
	"encoding/json"
	"fmt"
	"math"
	"reflect"
	"slices"
	"strconv"
	"strings"
)

type change struct {
	ID     int   `json:"id"`
	Field  field `json:"field"`
	Before any   `json:"before"`
	After  any   `json:"after"`
	seed   object
}
type conflict struct {
	Field      field `json:"field"`
	ChartValue any   `json:"chart_value"`
	DeckValues []any `json:"deck_values"`
}
type review struct {
	Views       []string   `json:"views"`
	Scope       string     `json:"scope"`
	Changes     []change   `json:"changes"`
	Conflicts   []conflict `json:"conflicts"`
	Diagnostics []string   `json:"diagnostics"`
}

func numeric(v any) bool {
	switch v.(type) {
	case json.Number, float64, int:
		return true
	}
	return false
}
func different(current, old any, physical bool) bool {
	if numeric(current) && numeric(old) {
		if reflect.DeepEqual(current, old) {
			return false
		}
		if physical {
			return math.Abs(number(current, 0)-number(old, 0)) > tolerance
		}
		return !sameDecimal(current, old)
	}
	switch x := current.(type) {
	case object:
		y, ok := old.(object)
		if !ok || len(x) != len(y) {
			return true
		}
		for key, value := range x {
			stored, ok := y[key]
			if !ok || different(value, stored, physical) {
				return true
			}
		}
		return false
	case []any:
		y, ok := old.([]any)
		if !ok || len(x) != len(y) {
			return true
		}
		for index, value := range x {
			if different(value, y[index], physical) {
				return true
			}
		}
		return false
	default:
		return !reflect.DeepEqual(current, old)
	}
}
func nonLayout(doc object, kind string) object {
	clean := clone(doc).(object)
	stripLayout(clean, kind)
	return clean
}
func clone(value any) any {
	switch v := value.(type) {
	case object:
		m := object{}
		for key, value := range v {
			m[key] = clone(value)
		}
		return m
	case []any:
		list := make([]any, 0, len(v))
		for _, item := range v {
			list = append(list, clone(item))
		}
		return list
	default:
		return value
	}
}
func stripLayout(node object, kind string) {
	attrs := attributes(node)
	switch kind {
	case "root":
		delete(attrs, tableKey)
	case "transition":
		delete(attrs, drawingKey)
	default:
		delete(attrs, "position")
		for _, axis := range axes {
			for _, name := range aliases(axis) {
				delete(attrs, name)
			}
		}
	}
	if len(attrs) == 0 {
		delete(node, "other_attributes")
	}
	for _, childKind := range []string{"state", "parallel", "history", "final", "transition"} {
		for _, child := range arr(node[childKind]) {
			stripLayout(obj(child), childKind)
		}
	}
}
func ordinal(v any) (int, bool) {
	switch item := v.(type) {
	case int:
		return item, item >= 0
	case json.Number:
		index, err := strconv.Atoi(item.String())
		return index, err == nil && index >= 0
	}
	return 0, false
}
func locate(chart object, scope []any) (object, error) {
	if len(scope) == 0 {
		return nil, bad("invalid-state-locator", "")
	}
	node := chart
	for _, component := range scope {
		key := str(component)
		var found object
		if strings.HasPrefix(key, "`") {
			kind, index, ok := strings.Cut(key[1:], ":")
			ordinal, err := strconv.Atoi(index)
			choices := arr(node[kind])
			if !ok || !slices.Contains(stateKinds, kind) || err != nil || ordinal < 0 || ordinal >= len(choices) {
				return nil, bad("invalid-anonymous-state-locator", key)
			}
			found = obj(choices[ordinal])
			if str(found["id"]) != "" {
				return nil, bad("anonymous-state-identity-changed", key)
			}
		} else if key != "" {
			for _, kind := range stateKinds {
				for _, candidate := range arr(node[kind]) {
					child := obj(candidate)
					if str(child["id"]) != key {
						continue
					}
					if found != nil {
						return nil, bad("ambiguous-state", key)
					}
					found = child
				}
			}
		}
		if found == nil {
			return nil, bad("missing-state", key)
		}
		node = found
	}
	return node, nil
}
func branchField(f field) bool { return f.Kind == "tag" || f.Kind == "label" || f.Kind == "route" }
func sourceTransition(chart object, f field) (object, []any, int, error) {
	if len(f.Owner) != 5 {
		return nil, nil, 0, bad("invalid-branch-owner", "")
	}
	state, err := locate(chart, arr(f.Owner[0]))
	if err != nil {
		return nil, nil, 0, err
	}
	transition, valid := ordinal(f.Owner[1])
	index, ok := ordinal(f.Owner[2])
	transitions := arr(state["transition"])
	if !valid || !ok || transition >= len(transitions) || str(f.Owner[3]) == "" {
		return nil, nil, 0, bad("invalid-transition-locator", "")
	}
	owner := obj(transitions[transition])
	targets := arr(owner["target"])
	matches := 0
	for _, item := range targets {
		if item == f.Owner[3] {
			matches++
		}
	}
	if index >= len(targets) || targets[index] != f.Owner[3] || matches != 1 {
		return nil, nil, 0, bad("Ambiguous transition target mapping.", "")
	}
	return owner, transitions, transition, nil
}
func decoded(node object, key string, defaults object) (object, bool, error) {
	old, exists := attributes(node)[key]
	if !exists {
		return defaults, true, nil
	}
	_, lexical := old.(string)
	value := extension(old)
	if !sameDecimal(value["version"], 1) {
		return nil, false, bad("invalid-layout-extension", key)
	}
	return value, lexical, nil
}
func saveExtension(node object, key string, value object, lexical bool) error {
	attrs := ensure(node, "other_attributes")
	if lexical {
		raw, err := json.Marshal(value)
		if err != nil {
			return err
		}
		attrs[key] = string(raw)
	} else {
		attrs[key] = value
	}
	return nil
}
func drawingPart(chart object, f field, seed object) (owner, drawing, half object, lexical bool, err error) {
	owner, _, _, err = sourceTransition(chart, f)
	if err != nil {
		return
	}
	drawing, lexical, err = decoded(owner, drawingKey, object{"version": 1, "branches": []any{}})
	if err != nil {
		return
	}
	direction, target := str(f.Owner[4]), str(f.Owner[3])
	if direction != "outgoing" && direction != "incoming" && direction != "local" {
		err = bad("invalid-branch-direction", direction)
		return
	}
	var targetBranch object
	for _, entry := range arr(drawing["branches"]) {
		branch := obj(entry)
		if str(branch["target"]) == target {
			if targetBranch != nil {
				err = bad("ambiguous-drawing-branch", target)
				return
			}
			targetBranch = branch
		}
	}
	if seed == nil {
		half = obj(targetBranch[direction])
		return
	}
	sheets := obj(seed["sheets"])
	if len(sheets) == 0 {
		err = bad("invalid-layout-seed", target)
		return
	}
	if targetBranch == nil {
		targetBranch = object{"target": target}
		drawing["branches"] = append(arr(drawing["branches"]), targetBranch)
	}
	for key, sheet := range sheets {
		existing := obj(targetBranch[key])
		if existing == nil {
			targetBranch[key] = object{"sheet": sheet}
			continue
		}
		if different(existing["sheet"], sheet, false) || targetBranch["local"] != nil && len(sheets) > 1 {
			err = bad("The authored drawing uses another sheet.", "")
			return
		}
	}
	half = obj(targetBranch[direction])
	if half == nil {
		err = bad("invalid-layout-seed", direction)
	}
	return
}
func routeCoordinate(half object, f field, seed object) (object, string, error) {
	parts := strings.Split(f.Name, ".")
	axis := parts[len(parts)-1]
	if !slices.Contains(axes[:], axis) {
		return nil, axis, bad("invalid-layout-axis", axis)
	}
	geometryKey := map[string]string{"tag": "tag", "route": "path", "label": "label"}[f.Kind]
	if half[geometryKey] == nil && seed != nil {
		half[geometryKey] = clone(seed["geometry"])
	}
	geometry := obj(half[geometryKey])
	switch f.Kind {
	case "tag":
		return obj(geometry["origin"]), axis, nil
	case "label":
		return geometry, axis, nil
	case "route":
		if geometry == nil {
			return nil, axis, nil
		}
		switch len(parts) {
		case 2:
			if parts[0] == "start" {
				return obj(geometry["start"]), axis, nil
			}
		case 3:
			index, err := strconv.Atoi(parts[0])
			segments := arr(geometry["segments"])
			if err == nil && index >= 0 && index < len(segments) && slices.Contains([]string{"end", "first", "second"}, parts[1]) {
				return obj(obj(segments[index])[parts[1]]), axis, nil
			}
		}
	}
	return nil, axis, bad("invalid-layout-field", f.Name)
}
func saved(chart object, f field) (any, error) {
	switch f.Kind {
	case "state":
		state, err := locate(chart, f.Owner)
		if err != nil {
			return nil, err
		}
		value, _, err := coordinates(attributes(state), f.Name)
		if err != nil || value == nil {
			return value, err
		}
		p, err := plainDecimal(value)
		return json.Number(p), err
	case "table":
		layout, _, err := decoded(chart, tableKey, object{"version": 1, "tables": object{}})
		if err != nil {
			return nil, err
		}
		if len(f.Owner) != 1 {
			return nil, bad("invalid-table-owner", f.Name)
		}
		return obj(obj(layout["tables"])[str(f.Owner[0])])[f.Name], nil
	default:
		_, _, half, _, err := drawingPart(chart, f, nil)
		if err != nil {
			return nil, err
		}
		point, axis, err := routeCoordinate(half, f, nil)
		if err != nil {
			return nil, err
		}
		value := point[axis]
		if value == nil {
			return nil, nil
		}
		p, err := plainDecimal(value)
		return json.Number(p), err
	}
}
func applyChange(doc object, c change) error {
	f := c.Field
	switch f.Kind {
	case "state":
		state, err := locate(doc, f.Owner)
		if err != nil {
			return err
		}
		attrs := ensure(state, "other_attributes")
		_, matches, err := coordinates(attrs, f.Name)
		if err != nil {
			return err
		}
		if len(matches) == 0 {
			matches = []coordinate{{"position_" + f.Name, ""}}
		}
		plain, err := plainDecimal(c.After)
		if err != nil {
			return err
		}
		for _, match := range matches {
			var value any = json.Number(plain)
			if _, lexical := match.original.(string); lexical {
				value = plain
			}
			if match.spelling != "position" {
				attrs[match.spelling] = value
				continue
			}
			if legacy := obj(attrs["position"]); legacy != nil {
				legacy[f.Name] = value
			} else {
				parts := strings.Split(str(attrs["position"]), ",")
				index := 0
				if f.Name == "y" {
					index = 1
				}
				parts[index] = plain
				attrs["position"] = strings.Join(parts, ",")
			}
		}
		return nil
	case "table":
		layout, lexical, err := decoded(doc, tableKey, object{"version": 1, "tables": object{}})
		if err != nil {
			return err
		}
		table := ensure(ensure(layout, "tables"), str(f.Owner[0]))
		table[f.Name] = c.After
		return saveExtension(doc, tableKey, layout, lexical)
	default:
		transition, drawing, half, lexical, err := drawingPart(doc, f, c.seed)
		if err != nil {
			return err
		}
		point, axis, err := routeCoordinate(half, f, c.seed)
		if err != nil {
			return err
		}
		if point == nil {
			return bad("invalid-layout-field", f.Name)
		}
		point[axis] = c.After
		return saveExtension(transition, drawingKey, drawing, lexical)
	}
}
func branchOrder(before, after object, f field) error {
	lead, old, ordinal, err := sourceTransition(before, f)
	if err != nil {
		return err
	}
	_, current, _, err := sourceTransition(after, f)
	if err != nil {
		return err
	}
	behavior := nonLayout(lead, "transition")
	count := 0
	reorder := false
	for index, oldTransition := range old {
		if !different(nonLayout(obj(oldTransition), "transition"), behavior, false) {
			count++
			if different(oldTransition, current[index], false) {
				reorder = true
			}
		}
	}
	if count > 1 && reorder {
		return bad("Ambiguous transition order for indistinguishable siblings.", "")
	}
	if f.Kind == "route" {
		oldPath, err := pathKinds(before, f)
		if err != nil {
			return err
		}
		newPath, err := pathKinds(after, f)
		if err != nil {
			return err
		}
		if !slices.Equal(oldPath, newPath) {
			return bad("The current chart changes the route's segment sequence.", strconv.Itoa(ordinal))
		}
	}
	return nil
}
func pathKinds(chart object, f field) ([]string, error) {
	_, _, half, _, err := drawingPart(chart, f, nil)
	if err != nil {
		return nil, err
	}
	var kinds []string
	for _, s := range arr(obj(half["path"])["segments"]) {
		kinds = append(kinds, str(obj(s)["kind"]))
	}
	return kinds, nil
}
func sheetKey(m descriptor, b binding) [4]string { return [4]string{m.Chart, m.View, m.Sheet, b.slide} }
func pairHostsValid(m descriptor, i *inspection) bool {
	if len(i.Pairs[m.Pair]) != 2 {
		return false
	}
	for _, key := range i.Pairs[m.Pair] {
		peer := i.Objects[key]
		direction := "incoming"
		if peer.Role == "OUTPUT" {
			direction = "outgoing"
		}
		if str(peer.Host["direction"]) != direction {
			return false
		}
		for _, name := range []string{"source", "transition", "target", "target_id"} {
			if different(peer.Host[name], m.Host[name], false) {
				return false
			}
		}
	}
	return true
}

type proposals struct {
	observations []observation
	seed         object
}

func newReview(i *inspection, original, current object) (*review, error) {
	result := &review{Views: i.Views, Scope: i.scope, Changes: []change{}, Conflicts: []conflict{}, Diagnostics: []string{}}
	if different(nonLayout(original, "root"), nonLayout(current, "root"), false) {
		result.Diagnostics = append(result.Diagnostics, "Stale chart behavior for "+i.Roots[0]+".")
		return result, nil
	}
	raw, exists := i.Positions["observations"]
	descriptions := obj(raw)
	if exists && descriptions == nil {
		return nil, bad("invalid-layout-observations", "")
	}
	frames := map[[4]string]*matrix{}
	for _, key := range keys(descriptions) {
		observed := obj(descriptions[key])
		m := i.Objects[key]
		kind := str(observed["kind"])
		if m.Chart == "" || kind == "" {
			return nil, bad("invalid-layout-observations", key)
		}
		binding, exists := i.bindings[key]
		if !exists || kind != "frame" {
			continue
		}
		index := sheetKey(m, binding)
		if _, duplicate := frames[index]; duplicate {
			frames[index] = nil
			result.Diagnostics = append(result.Diagnostics, key+": duplicate sheet frame.")
			continue
		}
		matrix, err := binding.frame(arr(observed["dimensions"]))
		if err != nil {
			frames[index] = nil
			result.Diagnostics = append(result.Diagnostics, key+": "+err.Error())
		} else {
			frames[index] = &matrix
		}
	}
	pending := map[string]proposals{}
	for _, key := range keys(i.bindings) {
		bound := i.bindings[key]
		m := i.Objects[key]
		observed := obj(descriptions[key])
		kind := str(observed["kind"])
		if observed == nil || kind == "frame" {
			continue
		}
		frame := frames[sheetKey(m, bound)]
		if frame == nil {
			result.Diagnostics = append(result.Diagnostics, key+": An intact sheet frame is required.")
			continue
		}
		if kind == "tag" && !pairHostsValid(m, i) {
			result.Diagnostics = append(result.Diagnostics, key+": Paired tags do not identify the same authored branch.")
			continue
		}
		observedFields, issues, err := observeNative(m, observed, bound, *frame)
		if err != nil {
			issues = append(issues, err.Error())
		}
		for _, issue := range issues {
			result.Diagnostics = append(result.Diagnostics, key+": "+issue)
		}
		for _, obs := range observedFields {
			if different(obs.value, obs.baseline, obs.physical) {
				id := obs.field.key()
				p := pending[id]
				p.observations = append(p.observations, obs)
				if seed := obj(observed["seed"]); seed != nil {
					p.seed = seed
				}
				pending[id] = p
			}
		}
	}
	for _, key := range keys(pending) {
		p := pending[key]
		if err := result.add(original, current, p); err != nil {
			result.Diagnostics = append(result.Diagnostics, p.observations[0].field.description()+": "+err.Error())
		}
	}
	return result, nil
}
func (out *review) add(original, current object, p proposals) error {
	winner := p.observations[0]
	f := winner.field
	for _, o := range p.observations {
		if !o.physical {
			winner = o
			break
		}
	}
	before, err := saved(original, f)
	if err != nil {
		return err
	}
	now, err := saved(current, f)
	if err != nil {
		return err
	}
	if branchField(f) {
		if err = branchOrder(original, current, f); err != nil {
			return err
		}
	}
	var values []any
	disagreement := false
	for _, o := range p.observations {
		values = append(values, o.value)
		if different(o.value, winner.value, winner.physical || o.physical) {
			disagreement = true
		}
	}
	if disagreement {
		out.Diagnostics = append(out.Diagnostics, f.description()+": conflicting edits between views.")
		out.Conflicts = append(out.Conflicts, conflict{f, now, values})
		return nil
	}
	if now != nil && !different(winner.value, now, winner.physical) {
		return nil
	}
	if different(now, before, false) {
		out.Diagnostics = append(out.Diagnostics, f.description()+": position changed in both the chart and deck.")
		out.Conflicts = append(out.Conflicts, conflict{f, now, []any{winner.value}})
		return nil
	}
	c := change{len(out.Changes) + 1, f, now, winner.value, p.seed}
	if err := applyChange(clone(current).(object), c); err != nil {
		return err
	}
	out.Changes = append(out.Changes, c)
	return nil
}

// ImportOptions controls preview and explicit acceptance of layout changes.
type ImportOptions struct {
	Baseline, Current []byte
	Selected          []string
	Accept            []int
	AcceptAll         bool
}

func jsonLines(value any) ([]byte, error) {
	encoded, err := json.MarshalIndent(value, "", "  ")
	if err != nil {
		return nil, err
	}
	return append(encoded, '\n'), nil
}

// Import recovers the chart and writes a layout review into separate byte slices.
func Import(deck []byte, options ImportOptions) (chart, report []byte, diagnostics []string, err error) {
	if options.AcceptAll && len(options.Accept) > 0 {
		return nil, nil, nil, bad("Choose --accept or --accept-all.", "")
	}
	var supplied *baseline
	if options.Baseline != nil {
		supplied, err = parseBaseline(options.Baseline)
		if err != nil {
			return nil, nil, nil, err
		}
	}
	i, err := inspect(deck, supplied, options.Selected)
	if err != nil {
		return nil, nil, nil, err
	}
	if len(i.Roots) != 1 {
		return nil, nil, nil, bad("The CLI requires a single root chart.", "")
	}
	if i.scope == "selected" && options.Current == nil {
		return nil, nil, nil, bad("fragment-current-required", "")
	}
	source := i.charts[i.Roots[0]]
	original, err := jsonObject(source)
	if err != nil {
		return nil, nil, nil, err
	}
	current := clone(original).(object)
	if options.Current != nil {
		current, err = jsonObject(options.Current)
		if err != nil {
			return nil, nil, nil, err
		}
	}
	result, err := newReview(i, original, current)
	if err != nil {
		return nil, nil, nil, err
	}
	for _, id := range options.Accept {
		if id < 1 || id > len(result.Changes) {
			return nil, nil, nil, bad("The selected change is absent from this review.", fmt.Sprint(id))
		}
	}
	report, err = jsonLines(result)
	if err != nil {
		return nil, nil, nil, err
	}
	if options.Current == nil && len(options.Accept) == 0 && (!options.AcceptAll || len(result.Changes) == 0) {
		return source, report, result.Diagnostics, nil
	}
	for _, c := range result.Changes {
		if options.AcceptAll || slices.Contains(options.Accept, c.ID) {
			if err = applyChange(current, c); err != nil {
				return nil, nil, nil, err
			}
		}
	}
	chart, err = jsonLines(current)
	return chart, report, result.Diagnostics, err
}
