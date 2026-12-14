/*
Agent Name: converter-order
Part of the scjson project.
Developed by Softoboros Technology Inc.
Licensed under the BSD 1-Clause License.
*/
package com.softobros;

import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;

/** Resolve each order token against the next payload of the same kind on this owner. */
final class ChildOrder {
    static final String NS = "http://www.w3.org/2005/07/scxml";
    static final Set<String> FIELDS = Set.of("state_order", "region_order", "execution_order");
    private static final List<String> STATES = List.of("state", "parallel", "final");
    private static final List<String> REGIONS = List.of("state", "parallel");
    private static final List<String> ACTIONS = List.of("raise", "if", "foreach", "send", "script",
            "assign", "log", "cancel", "elseif", "else", "other_element");

    private ChildOrder() {}

    static String field(String owner) {
        return switch (owner) {
            case "scxml", "state" -> "state_order";
            case "parallel" -> "region_order";
            case "onentry", "onexit", "transition", "foreach", "if", "finalize" -> "execution_order";
            default -> "";
        };
    }

    static List<String> kinds(String field) {
        return switch (field) {
            case "state_order" -> STATES;
            case "region_order" -> REGIONS;
            case "execution_order" -> ACTIONS;
            default -> List.of();
        };
    }

    static boolean keep(Map<String, Object> map, String key) {
        return FIELDS.stream().anyMatch(f -> map.containsKey(f)
                && kinds(f).contains(ScjsonConverter.mapStructuralKey(key)));
    }

    static void checkMarker(String owner, String kind, boolean afterElse) {
        if (("else".equals(kind) || "elseif".equals(kind)) && (!"if".equals(owner) || afterElse)) {
            throw new ScjsonConversionException("Invalid " + kind + " on " + owner);
        }
    }

    static Iterable<Map.Entry<String, Object>> entries(String owner, Map<String, Object> map) {
        String field = field(owner);
        for (String key : FIELDS) {
            if (map.containsKey(key) && !key.equals(field)) {
                throw new ScjsonConversionException(key + " on " + owner);
            }
        }
        if (map.containsKey("elseif") || map.containsKey("else_value")) {
            checkMarker(owner, "else", false);
            if (map.get("else_value") instanceof List<?> values && values.size() > 1) {
                throw new ScjsonConversionException("Multiple else markers");
            }
        }
        boolean explicit = !field.isEmpty() && map.containsKey(field);
        if (!explicit && (field.isEmpty() || field.equals("execution_order"))) {
            return map.entrySet();
        }
        List<Map.Entry<String, Object>> result = new ArrayList<>();
        Map<String, ArrayDeque<Map.Entry<String, Object>>> queues = new HashMap<>();
        int insertion = -1;
        for (var entry : map.entrySet()) {
            String key = entry.getKey();
            if (key.equals(field)) continue;
            String kind = ScjsonConverter.mapStructuralKey(key);
            if (!kinds(field).contains(kind)) {
                result.add(entry);
                continue;
            }
            if (insertion < 0) insertion = result.size();
            Object value = entry.getValue();
            if (value == null) continue;
            for (Object item : value instanceof List<?> items ? items : List.of(value)) {
                if (!(item instanceof Map<?, ?> payload)) {
                    throw new ScjsonConversionException("Expected object for " + key);
                }
                String token = kind;
                if (kind.equals("other_element")) {
                    if (!(payload.get("qname") instanceof String qname) || qname.isEmpty()
                            || qname.startsWith("{" + NS + "}")) {
                        throw new ScjsonConversionException("Invalid extension name");
                    }
                    token = qname.startsWith("{") ? qname : "{}" + qname;
                }
                queues.computeIfAbsent(token, k -> new ArrayDeque<>()).add(Map.entry(key, item));
            }
        }
        List<Map.Entry<String, Object>> ordered = new ArrayList<>();
        if (explicit) {
            if (!(map.get(field) instanceof List<?> order)) {
                throw new ScjsonConversionException("Expected array for " + field);
            }
            boolean afterElse = false;
            for (Object token : order) {
                if (!(token instanceof String kind) || !queues.containsKey(kind) || queues.get(kind).isEmpty()) {
                    throw new ScjsonConversionException("Unknown or excess child in " + field);
                }
                checkMarker(owner, kind, afterElse);
                afterElse |= kind.equals("else");
                ordered.add(queues.get(kind).remove());
            }
            if (queues.values().stream().anyMatch(q -> !q.isEmpty())) {
                throw new ScjsonConversionException("Missing child in " + field);
            }
        } else {
            for (String kind : kinds(field)) {
                if (queues.containsKey(kind)) ordered.addAll(queues.get(kind));
            }
        }
        if (insertion >= 0) result.addAll(insertion, ordered);
        return result;
    }
}
