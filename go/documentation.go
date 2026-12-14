/*
Agent Name: converter-documentation
Part of the scjson project.
Developed by Softoboros Technology Inc.
Licensed under the BSD 1-Clause License.
*/
package main

import (
	"errors"
	"strings"

	"github.com/beevik/etree"
)

// repairComment removes blank edges and a common indentation margin.
func repairComment(text string) string {
	if !strings.Contains(text, "\n") {
		return strings.TrimSpace(text)
	}
	lines := strings.Split(text, "\n")
	for len(lines) != 0 && strings.TrimSpace(lines[0]) == "" {
		lines = lines[1:]
	}
	for len(lines) != 0 && strings.TrimSpace(lines[len(lines)-1]) == "" {
		lines = lines[:len(lines)-1]
	}
	margin := len(text)
	for _, line := range lines {
		if strings.TrimSpace(line) != "" {
			if n := len(line) - len(strings.TrimLeft(line, " \t")); n < margin {
				margin = n
			}
		}
	}
	for i, line := range lines {
		if len(line) >= margin {
			lines[i] = line[margin:]
		}
	}
	return strings.Join(lines, "\n")
}

func collectHelp(entries []interface{}, text string) []interface{} {
	if body := repairComment(text); body != "" {
		return append(entries, body)
	}
	return entries
}

// validateHelp runs before cleanup or grouping can discard malformed values.
func validateHelp(value interface{}) error {
	switch node := value.(type) {
	case map[string]interface{}:
		for key, v := range node {
			if key == "attributes" || key == "other_attributes" {
				continue
			}
			if key == "help_text" {
				list, ok := v.([]interface{})
				if !ok {
					return errors.New("help_text must be an array")
				}
				for _, entry := range list {
					if _, ok := entry.(string); !ok {
						return errors.New("help_text entries must be strings")
					}
				}
			} else if err := validateHelp(v); err != nil {
				return err
			}
		}
	case []interface{}:
		for _, item := range node {
			if err := validateHelp(item); err != nil {
				return err
			}
		}
	}
	return nil
}

func emitHelp(parent *etree.Element, node map[string]interface{}) {
	entries, _ := node["help_text"].([]interface{})
	for _, entry := range entries {
		text := entry.(string)
		if strings.TrimSpace(text) == "" {
			continue
		}
		for strings.Contains(text, "--") {
			text = strings.ReplaceAll(text, "--", "- -")
		}
		if strings.HasSuffix(text, "-") {
			text += " "
		}
		parent.CreateComment(text)
	}
}

func addDocumentedChild(parent *etree.Element, name string, node map[string]interface{}) {
	emitHelp(parent, node)
	parent.AddChild(mapToElement(name, node))
}
