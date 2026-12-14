/*
Agent Name: go-converter-order

Part of the scjson project.
Developed by Softoboros Technology Inc.
Licensed under the BSD 1-Clause License.

Capture mixed XML child kinds and resolve explicit SCJSON order by occurrence.
*/
package main

import (
	"fmt"
	"strings"

	"github.com/beevik/etree"
)

const scxmlNS = "http://www.w3.org/2005/07/scxml"

func orderField(owner string) string {
	switch owner {
	case "scxml", "state":
		return "state_order"
	case "parallel":
		return "region_order"
	case "transition", "onentry", "onexit", "if", "foreach", "finalize":
		return "execution_order"
	}
	return ""
}

func orderedKind(field, kind string) bool {
	switch field {
	case "state_order":
		return kind == "state" || kind == "parallel" || kind == "final"
	case "region_order":
		return kind == "state" || kind == "parallel"
	case "execution_order":
		switch kind {
		case "log", "assign", "send", "raise", "cancel", "script", "if", "foreach", "elseif", "else", "other_element":
			return true
		}
	}
	return false
}

func xmlKind(key string) string {
	if tag, ok := reverseRenameChildKeys[key]; ok {
		return tag
	}
	return key
}

// Capture only mixed kinds. Repeated children of one kind already have an array.
func captureOrder(node map[string]interface{}, field string, kinds []interface{}) {
	for _, k := range kinds {
		if k != kinds[0] {
			node[field] = kinds
			return
		}
	}
}

type orderedChild struct {
	kind    string
	payload map[string]interface{}
}

// An internal sequence is never decoded from JSON or emitted as an XML attribute.
type orderedGroup []orderedChild

func orderedPayload(node map[string]interface{}, key string) bool {
	for _, field := range []string{"execution_order", "region_order", "state_order"} {
		if _, ok := node[field]; ok && orderedKind(field, xmlKind(key)) {
			return true
		}
	}
	return false
}

func cleanPayload(key string, child interface{}) interface{} {
	if v := removeEmptyWithKey(key, child); v != nil {
		return v
	}
	return map[string]interface{}{}
}

func orderItems(v interface{}) []interface{} {
	if v == nil {
		return nil
	}
	if values, ok := v.([]interface{}); ok {
		return values
	}
	return []interface{}{v}
}

// Resolve order before empty-value pruning can erase invalid fields or occurrences.
// Walk typed children only. Wildcard payloads and attribute dictionaries are opaque.
func prepareOrders(owner string, node map[string]interface{}) error {
	field := orderField(owner)
	for _, key := range []string{"state_order", "region_order", "execution_order"} {
		if _, present := node[key]; present && key != field {
			return fmt.Errorf("%s is invalid on %s", key, owner)
		}
	}
	if owner != "if" && (node["elseif"] != nil || node["else_value"] != nil) {
		return fmt.Errorf("branch marker outside if")
	}
	if len(orderItems(node["else_value"])) > 1 {
		return fmt.Errorf("multiple else markers")
	}
	raw, explicit := node[field]
	explicit = explicit && field != ""
	if !explicit && (field == "state_order" || field == "region_order") {
		// The legacy structural fallback is state, parallel, final, never map order.
		var grouped []interface{}
		for _, kind := range []string{"state", "parallel", "final"} {
			if orderedKind(field, kind) {
				for range orderItems(node[kind]) {
					grouped = append(grouped, kind)
				}
			}
		}
		if len(grouped) > 0 {
			raw, explicit = grouped, true
		}
	}
	order, ok := raw.([]interface{})
	if explicit && !ok {
		return fmt.Errorf("%s must be an array", field)
	}
	queues := make(map[string]orderedGroup)
	for key, value := range node {
		kind := xmlKind(key)
		if field == "execution_order" && (key == "if" || key == "else" || key == "raise") {
			return fmt.Errorf("noncanonical action field %s", key)
		}
		ordered := explicit && orderedKind(field, kind)
		if !ordered && !scxmlElements[kind] {
			continue
		}
		for _, entry := range orderItems(value) {
			child, valid := entry.(map[string]interface{})
			if !valid {
				if ordered {
					return fmt.Errorf("%s requires object children for %s", field, key)
				}
				continue
			}
			tag := kind
			if kind == "other_element" {
				qname, _ := child["qname"].(string)
				if qname == "" || strings.HasPrefix(qname, "{"+scxmlNS+"}") {
					return fmt.Errorf("%s requires an extension name", field)
				}
				tag = qname
				if !strings.HasPrefix(tag, "{") {
					tag = "{}" + tag
				}
				if _, local, ok := strings.Cut(tag, "}"); !ok || local == "" {
					return fmt.Errorf("malformed extension name %q", qname)
				}
			} else {
				if kind == "content" && isScxmlLike(child) {
					tag = "scxml"
				}
				if err := prepareOrders(tag, child); err != nil {
					return err
				}
			}
			if ordered {
				queues[tag] = append(queues[tag], orderedChild{tag, child})
			}
		}
		if ordered {
			delete(node, key)
		}
	}
	if !explicit {
		return nil
	}
	sequence := make(orderedGroup, 0, len(order))
	sawElse := false
	for _, item := range order {
		kind, ok := item.(string)
		if !ok || len(queues[kind]) == 0 {
			return fmt.Errorf("%s has unknown or excess child %v", field, item)
		}
		if kind == "elseif" || kind == "else" {
			if owner != "if" || sawElse {
				return fmt.Errorf("invalid %s marker in %s", kind, owner)
			}
			sawElse = kind == "else"
		}
		sequence = append(sequence, queues[kind][0])
		queues[kind] = queues[kind][1:]
	}
	for kind, rest := range queues {
		if len(rest) > 0 {
			return fmt.Errorf("%s omits %s", field, kind)
		}
	}
	node[field] = sequence
	return nil
}

// Check the original element stream before a second else can overwrite the first.
func validateMarkers(parent *etree.Element) error {
	sawElse := false
	for _, child := range parent.ChildElements() {
		if child.NamespaceURI() != parent.NamespaceURI() && child.NamespaceURI() != scxmlNS {
			continue
		}
		if child.Tag == "elseif" || child.Tag == "else" {
			if parent.Tag != "if" || sawElse {
				return fmt.Errorf("invalid %s marker in %s", child.Tag, parent.Tag)
			}
			sawElse = child.Tag == "else"
		}
		if scxmlElements[child.Tag] {
			if err := validateMarkers(child); err != nil {
				return err
			}
		}
	}
	return nil
}

// Preserve the namespace when an executable extension shares a standard local name.
func extensionName(elem *etree.Element) string {
	return "{" + elem.NamespaceURI() + "}" + elem.Tag
}
