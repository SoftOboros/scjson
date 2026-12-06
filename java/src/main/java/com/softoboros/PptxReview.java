/*
 * Agent Name: java-pptx-review
 *
 * Part of the scjson project.
 * Developed by Softoboros Technology Inc.
 * Licensed under the BSD 1-Clause License.
 */
package com.softobros;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import java.util.TreeSet;

import static com.softobros.PptxGeometry.*;
import static com.softobros.PptxPackage.*;
import static com.softobros.PptxScene.*;

/** Reconciles native observations with their baseline and the current authored layout. */
final class PptxReview {
    private static final Set<String> BRANCH_FIELDS = Set.of("tag", "label", "route");
    private static final Set<String> DIRECTIONS = Set.of("local", "outgoing", "incoming");

    private PptxReview() {}

    record Change(Field field, JsonNode before, JsonNode after, JsonNode seed) {}
    record Result(ObjectNode document, List<Change> changes, ArrayNode conflicts, List<String> diagnostics) {
        ObjectNode apply(List<Integer> selected) {
            var copy = document.deepCopy();
            for (int index : new TreeSet<>(selected)) {
                update(copy, changes.get(index - 1));
            }
            return copy;
        }

        ObjectNode report(Inspection admitted) {
            var list = array();
            for (int i = 0; i < changes.size(); i++) {
                var change = changes.get(i);
                list.add(object("id", i + 1, "field", change.field.json(),
                        "before", change.before, "after", change.after));
            }
            return object("views", admitted.baseline().views, "scope", admitted.scope(), "changes", list,
                    "conflicts", conflicts, "diagnostics", diagnostics);
        }
    }

    private record Sheet(String slide, String chart, String view, String key) {
        static Sheet of(Binding binding) {
            var item = binding.descriptor();
            return new Sheet(binding.slide(), item.path("chart").asText(),
                    item.path("view").asText(), item.path("sheet").asText());
        }
    }

    static Result analyze(Inspection admitted, ObjectNode original, ObjectNode current) {
        if (changed(behavior(original, "root"), behavior(current, "root"), false)) {
            return new Result(current, List.of(), array(),
                    List.of("Stale chart behavior for " + admitted.baseline().roots.get(0) + "."));
        }
        var ledger = admitted.baseline().manifest.path("positions").path("observations");
        var observations = ledger.isMissingNode() ? object() : requireObject(ledger, "layout observations");
        observations.fields().forEachRemaining(entry -> {
            if (!admitted.baseline().objects.has(entry.getKey()) || !entry.getValue().isObject()
                    || !entry.getValue().path("kind").isTextual()) {
                throw error("invalid-layout-observations");
            }
        });
        List<String> diagnostics = new ArrayList<>();
        var frames = frames(admitted, observations, diagnostics);
        Map<Field, List<Observed>> proposed = new LinkedHashMap<>();
        for (var entry : admitted.bindings().entrySet()) {
            var binding = entry.getValue();
            var observation = observations.path(entry.getKey());
            var kind = observation.path("kind").asText();
            if (observation.isMissingNode() || kind.equals("frame")) {
                continue;
            }
            var issues = new ArrayList<String>();
            try {
                var frame = frames.get(Sheet.of(binding));
                if (frame == null) {
                    throw error("An intact sheet frame is required");
                }
                if (kind.equals("tag")) {
                    verifyPair(admitted.baseline(), binding.descriptor());
                }
                for (var measured : measure(binding, observation, frame, issues)) {
                    if (changed(measured.actual(), measured.atExport(), measured.physical())) {
                        proposed.computeIfAbsent(measured.field(), ignored -> new ArrayList<>()).add(measured);
                    }
                }
            } catch (IllegalArgumentException e) {
                issues.add(e.getMessage());
            }
            issues.forEach(issue -> diagnostics.add(entry.getKey() + ": " + issue));
        }

        var changes = new ArrayList<Change>();
        var conflicts = array();
        for (var entry : proposed.entrySet()) {
            try {
                reconcile(original, current, entry.getKey(), entry.getValue(), changes, conflicts, diagnostics);
            } catch (IllegalArgumentException e) {
                diagnostics.add(entry.getKey().name() + ": " + e.getMessage());
            }
        }
        return new Result(current, changes, conflicts, diagnostics);
    }

    private static Map<Sheet, Matrix> frames(Inspection admitted, ObjectNode observations, List<String> diagnostics) {
        Map<Sheet, Matrix> frames = new LinkedHashMap<>();
        Set<Sheet> seen = new HashSet<>();
        for (var entry : admitted.bindings().entrySet()) {
            var observation = observations.path(entry.getKey());
            if (!"frame".equals(observation.path("kind").asText())) {
                continue;
            }
            var sheet = Sheet.of(entry.getValue());
            if (!seen.add(sheet)) {
                frames.remove(sheet);
                diagnostics.add(entry.getKey() + ": Duplicate sheet frame.");
                continue;
            }
            try {
                frames.put(sheet, frame(entry.getValue().shape(), observation.path("dimensions")));
            } catch (IllegalArgumentException e) {
                diagnostics.add(entry.getKey() + ": " + e.getMessage());
            }
        }
        return frames;
    }

    private static void verifyPair(Baseline baseline, JsonNode descriptor) {
        var host = descriptor.path("host");
        var members = strings(baseline.pairs.get(descriptor.path("pair").asText()), "tag peers");
        for (String key : members) {
            var item = baseline.objects.path(key);
            var peer = item.path("host");
            String direction = "OUTPUT".equals(item.path("role").asText()) ? "outgoing" : "incoming";
            if (!direction.equals(peer.path("direction").asText())
                    || List.of("source", "transition", "target", "target_id").stream()
                        .anyMatch(field -> !Objects.equals(peer.get(field), host.get(field)))) {
                throw error("Paired tags do not identify the same authored branch");
            }
        }
    }

    private static void reconcile(ObjectNode original, ObjectNode current, Field field, List<Observed> group,
                                  List<Change> changes, ArrayNode conflicts, List<String> diagnostics) {
        var candidate = group.stream().filter(entry -> !entry.physical()).findFirst().orElse(group.get(0));
        var baseline = authored(original, field);
        var present = authored(current, field);
        if (BRANCH_FIELDS.contains(field.kind())) {
            verifyBranch(original, current, field);
        }
        boolean differentViews = group.stream().anyMatch(entry ->
                changed(entry.actual(), candidate.actual(), candidate.physical() || entry.physical()));
        if (!differentViews && present != null && !changed(candidate.actual(), present, candidate.physical())) {
            return;
        }
        if (differentViews || changed(present, baseline, false)) {
            diagnostics.add(field.kind() + " " + field.owner() + " " + field.name()
                    + (differentViews ? ": conflicting edits between views." : ": position changed in both the chart and deck."));
            conflicts.add(object("field", field.json(), "chart_value", present,
                    "deck_values", group.stream().map(Observed::actual).toList()));
            return;
        }
        var seed = candidate.seed();
        var addition = new Change(field, present, candidate.actual(), seed);
        // Exercise the exact setter on a disposable copy before offering a change.
        update(current.deepCopy(), addition);
        changes.add(addition);
    }

    private static ObjectNode stateAt(ObjectNode chart, JsonNode path) {
        if (!path.isArray() || path.isEmpty()) {
            throw error("A state locator must give its scoped ID path");
        }
        var owner = chart;
        for (var node : path) {
            String part = string(node, "state locator");
            JsonNode next;
            if (part.startsWith("@")) {
                var locator = part.substring(1).split(":", -1);
                if (locator.length != 2 || !KINDS.contains(locator[0])) {
                    throw error("Invalid anonymous state locator");
                }
                int ordinal = Integer.parseInt(locator[1]);
                next = owner.path(locator[0]).path(ordinal);
                if (!next.isObject() || !next.path("id").asText("").isEmpty()) {
                    throw error("Anonymous state identity changed");
                }
            } else {
                var here = owner;
                var matches = KINDS.stream().flatMap(kind -> items(here, kind).stream())
                        .filter(child -> part.equals(child.path("id").asText())).toList();
                if (matches.size() != 1) {
                    throw error("State identity is missing or ambiguous", part);
                }
                next = matches.get(0);
            }
            owner = requireObject(next, "resolved state");
        }
        return owner;
    }

    private static ObjectNode transitionAt(ObjectNode chart, Field field) {
        var owner = field.owner();
        var source = stateAt(chart, owner.path(0));
        int ordinal = owner.path(1).asInt(-1);
        int targetIndex = owner.path(2).asInt(-1);
        var target = string(owner.get(3), "target ID");
        var transition = source.path("transition").path(ordinal);
        var targets = items(transition, "target");
        if (targetIndex < 0 || targetIndex >= targets.size() || !target.equals(targets.get(targetIndex).asText())
                || targets.stream().filter(id -> target.equals(id.asText())).count() != 1) {
            throw error("Ambiguous transition target mapping");
        }
        return requireObject(transition, "transition");
    }

    private record Drawing(ObjectNode transition, ObjectNode drawing, ObjectNode half) {}

    private static Drawing branchHalf(ObjectNode chart, Field field, JsonNode seed) {
        var transition = transitionAt(chart, field);
        String direction = string(field.owner().get(4), "branch direction");
        if (!DIRECTIONS.contains(direction)) {
            throw error("Invalid branch direction");
        }
        var drawing = metadata(transition, DRAWING, object("version", 1, "branches", array()));
        var branches = requireArray(drawing.get("branches"), "drawing branches");
        var target = string(field.owner().get(3), "target");
        var matches = items(drawing, "branches").stream().filter(item -> target.equals(item.path("target").asText())).toList();
        if (matches.size() > 1) {
            throw error("Expected one drawing branch per authored target");
        }
        ObjectNode branch = matches.isEmpty() ? null : requireObject(matches.get(0), "drawing branch");
        if (seed != null) {
            if (branch == null) {
                branch = object("target", target);
                branches.add(branch);
            }
            var sheets = requireObject(seed.get("sheets"), "geometry seed sheets");
            if (!sheets.has(direction) || (branch.has("local") && sheets.size() > 1)) {
                throw error("The authored drawing uses another sheet");
            }
            var entries = sheets.fields();
            while (entries.hasNext()) {
                var entry = entries.next();
                if (!DIRECTIONS.contains(entry.getKey())) {
                    throw error("Invalid geometry seed sheet");
                }
                if (!branch.has(entry.getKey())) {
                    branch.set(entry.getKey(), object("sheet", entry.getValue()));
                }
                var owner = branch.path(entry.getKey()).path("sheet");
                if (!owner.equals(entry.getValue()) && !(owner.isMissingNode() && entry.getValue().isNull())) {
                    throw error("The authored drawing uses another sheet");
                }
            }
        }
        var half = branch != null && branch.path(direction).isObject() ? (ObjectNode) branch.path(direction) : object();
        return new Drawing(transition, drawing, half);
    }

    private static JsonNode branchPoint(ObjectNode half, Field field, JsonNode seed) {
        String property = switch (field.kind()) {
            case "tag", "label" -> field.kind();
            case "route" -> "path";
            default -> throw error("Invalid geometry field");
        };
        if (seed != null && !half.has(property)) {
            half.set(property, seed.path("geometry").deepCopy());
        }
        var geometry = half.path(property);
        if (field.kind().equals("tag")) {
            return geometry.path("origin");
        }
        if (field.kind().equals("label")) {
            return geometry;
        }
        var keys = field.name().split("\\.");
        if (keys.length == 2) {
            return geometry.path(keys[0]);
        }
        if (keys.length != 3) {
            throw error("Invalid route point locator");
        }
        return geometry.path("segments").path(Integer.parseInt(keys[0])).path(keys[1]);
    }

    private static String axis(Field field) {
        return field.name().substring(field.name().lastIndexOf('.') + 1);
    }

    private static ObjectNode tableLayout(ObjectNode chart) {
        return metadata(chart, TABLE_LAYOUT, object("version", 1, "tables", object()));
    }

    private static JsonNode authored(ObjectNode chart, Field field) {
        if (field.kind().equals("state")) {
            var value = coordinate(stateAt(chart, field.owner()), field.name());
            return value == null ? null : array(value).get(0);
        }
        if (field.kind().equals("table")) {
            return tableLayout(chart).path("tables").path(string(field.owner().get(0), "table owner")).get(field.name());
        }
        return branchPoint(branchHalf(chart, field, null).half, field, null).get(axis(field));
    }

    private static ObjectNode editableAttrs(ObjectNode host) {
        var existing = host.path("other_attributes");
        if (existing instanceof ObjectNode attributes) {
            return attributes;
        }
        if (!existing.isMissingNode()) {
            throw error("The chart's extension attributes are not an object");
        }
        var attributes = object();
        host.set("other_attributes", attributes);
        return attributes;
    }

    private static void update(ObjectNode chart, Change change) {
        var field = change.field;
        if (field.kind().equals("state")) {
            updateState(editableAttrs(stateAt(chart, field.owner())), field.name(), change.after);
            return;
        }
        if (field.kind().equals("table")) {
            var layout = tableLayout(chart);
            var tables = requireObject(layout.get("tables"), "tables");
            var key = string(field.owner().get(0), "table owner");
            if (!tables.has(key)) {
                tables.set(key, object());
            }
            requireObject(tables.get(key), "saved table").set(field.name(), change.after.deepCopy());
            saveMetadata(chart, TABLE_LAYOUT, layout);
            return;
        }
        var drawing = branchHalf(chart, field, change.seed);
        var point = requireObject(branchPoint(drawing.half, field, change.seed), "authored point");
        point.set(axis(field), change.after.deepCopy());
        saveMetadata(drawing.transition, DRAWING, drawing.drawing);
    }

    private static void saveMetadata(ObjectNode chart, String attribute, ObjectNode value) {
        var attrs = editableAttrs(chart);
        if (!attrs.path(attribute).isObject()) {
            attrs.put(attribute, new String(bytes(value), StandardCharsets.UTF_8));
        }
    }

    private static void updateState(ObjectNode attrs, String axis, JsonNode value) {
        var plain = value.decimalValue().stripTrailingZeros().toPlainString();
        boolean found = false;
        for (String alias : aliases(axis)) {
            if (attrs.has(alias)) {
                if (attrs.path(alias).isTextual()) {
                    attrs.put(alias, plain);
                } else {
                    attrs.set(alias, value);
                }
                found = true;
            }
        }
        var position = attrs.path("position");
        if (position instanceof ObjectNode point) {
            if (point.path(axis).isTextual()) {
                point.put(axis, plain);
            } else {
                point.set(axis, value);
            }
            found = true;
        } else if (position.isTextual()) {
            var parts = position.asText().split(",", -1);
            if (parts.length != 2) {
                throw error("Invalid position pair");
            }
            parts[axis.equals("x") ? 0 : 1] = plain;
            attrs.put("position", String.join(",", parts));
            found = true;
        }
        if (!found) {
            attrs.put("position_" + axis, plain);
        }
    }

    private static ObjectNode behavior(ObjectNode chart, String type) {
        var copy = chart.deepCopy();
        withoutLayout(copy, type);
        return copy;
    }

    private static void withoutLayout(ObjectNode node, String type) {
        if (node.path("other_attributes") instanceof ObjectNode attrs) {
            switch (type) {
                case "root" -> attrs.remove(TABLE_LAYOUT);
                case "transition" -> attrs.remove(DRAWING);
                default -> {
                    attrs.remove("position");
                    attrs.remove(aliases("x"));
                    attrs.remove(aliases("y"));
                }
            }
            if (attrs.isEmpty()) {
                node.remove("other_attributes");
            }
        }
        for (String kind : KINDS) {
            items(node, kind).forEach(child -> withoutLayout(requireObject(child, "state"), kind));
        }
        items(node, "transition").forEach(child -> withoutLayout(requireObject(child, "transition"), "transition"));
    }

    private static void verifyBranch(ObjectNode original, ObjectNode current, Field field) {
        var owner = field.owner().path(0);
        int ordinal = field.owner().path(1).asInt(-1);
        var left = items(stateAt(original, owner), "transition");
        var right = items(stateAt(current, owner), "transition");
        if (ordinal < 0 || ordinal >= left.size() || left.size() != right.size()) {
            throw error("Transition identity is ambiguous");
        }
        var reference = behavior(requireObject(left.get(ordinal), "transition"), "transition");
        int peers = 0;
        boolean reordered = false;
        for (int i = 0; i < left.size(); i++) {
            var candidate = requireObject(left.get(i), "transition");
            if (!changed(behavior(candidate, "transition"), reference, false)) {
                peers++;
                reordered |= changed(candidate, right.get(i), false);
            }
        }
        if (peers > 1 && reordered) {
            throw error("Ambiguous transition order for indistinguishable siblings");
        }
        if (field.kind().equals("route") && !segmentOrder(original, field).equals(segmentOrder(current, field))) {
            throw error("The current chart changes the route's segment sequence");
        }
    }

    private static List<String> segmentOrder(ObjectNode chart, Field field) {
        return items(branchHalf(chart, field, null).half.path("path"), "segments").stream()
                .map(segment -> segment.path("kind").asText()).toList();
    }
}
