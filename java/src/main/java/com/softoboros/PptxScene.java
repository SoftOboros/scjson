/*
 * Agent Name: java-pptx-scene
 *
 * Part of the scjson project.
 * Developed by Softoboros Technology Inc.
 * Licensed under the BSD 1-Clause License.
 */
package com.softobros;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.math.BigDecimal;
import java.nio.charset.StandardCharsets;
import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;

import static com.softobros.PptxPackage.*;

/** Maps canonically ordered chart elements to sheet-local editable PowerPoint marks. */
final class PptxScene {
    static final double FRAME_WIDTH = 1168, FRAME_HEIGHT = 606;
    static final int STATE_WIDTH = 178, STATE_HEIGHT = 64;
    static final int TAG_WIDTH = 142, TAG_HEIGHT = 30;
    static final String CHART = "CHART", DRAWING = "transition_drawing", TABLE_LAYOUT = "pptx_table_layout";
    static final List<String> AXES = List.of("x", "y");
    static final List<String> KINDS = List.of("state", "parallel", "final", "history");
    private static final double[] WIDTHS = {76, 186, 68, 68, 135, 158, 181};
    private static final List<String> HEADER = List.of("ID", "State / source", "X", "Y",
            "Event / kind", "Guard", "Target / invoke");

    record Point(double x, double y) {
        ObjectNode json() {
            return object("x", x, "y", y);
        }

        static Point read(JsonNode item) {
            return new Point(number(item.path("x")), number(item.path("y")));
        }
    }

    record Box(double x, double y, double width, double height) {
        Box(Point origin, double width, double height) {
            this(origin.x, origin.y, width, height);
        }
    }

    record RoutePoint(String key, Point point) {}
    record Command(String operation, List<RoutePoint> points) {}

    record Mark(String key, String role, ObjectNode host, ObjectNode observation, Box box, String style,
                String title, Sheet peer, String pair, List<Command> commands, Map<String, List<String>> rows) {
        Mark(String key, String role, ObjectNode host, ObjectNode observation, Box box, String style, String title) {
            this(key, role, host, observation, box, style, title, null, null, List.of(), Map.of());
        }
    }

    static final class Sheet {
        final String key;
        final String view;
        final String title;
        final List<Mark> marks = new ArrayList<>();
        final Map<String, Integer> tags = new LinkedHashMap<>();

        Sheet(String key, String view, String title) {
            this.key = key;
            this.view = view;
            this.title = title;
        }
    }

    private static final class State {
        final String key;
        final List<String> path;
        final String kind;
        final JsonNode raw;
        final Point origin;
        final List<String> axes;
        final Sheet bubble;
        Sheet detail;
        Sheet table;

        State(String key, List<String> path, String kind, JsonNode raw, Point origin, List<String> axes, Sheet bubble) {
            this.key = key;
            this.path = path;
            this.kind = kind;
            this.raw = raw;
            this.origin = origin;
            this.axes = axes;
            this.bubble = bubble;
        }

        String id() {
            return path.get(path.size() - 1);
        }

        String title() {
            return String.join(" / ", path);
        }

        String owner() {
            return path.size() > 1 ? path.get(path.size() - 2) : null;
        }
    }

    private record Child(String kind, int ordinal, JsonNode raw) {}
    private record Branch(State source, int ordinal, int targetIndex, String targetId, JsonNode transition) {
        ObjectNode host(String direction) {
            return object("source", source.path, "transition", ordinal, "target", targetIndex,
                    "target_id", targetId, "direction", direction);
        }
    }
    private record Row(String key, List<String> values, State state, List<Branch> branches) {}
    private record Reference(Sheet sheet, String row, Branch branch) {}
    private record TagEnds(Point outgoing, Point incoming) {}

    private final ObjectNode chart;
    private final String title;
    private final List<State> states = new ArrayList<>();
    private final Map<String, List<State>> byId = new LinkedHashMap<>();
    private final List<Sheet> tables = new ArrayList<>();
    private final List<Sheet> bubbles = new ArrayList<>();
    final List<String> diagnostics = new ArrayList<>();
    final ObjectNode pairs = object();
    final List<String> views;
    final List<Sheet> sheets = new ArrayList<>();

    PptxScene(ObjectNode chart, String mode) {
        this.chart = chart;
        title = text(chart.path("name").asText("Statechart"));
        views = switch (mode) {
            case "tabular" -> List.of("TABULAR");
            case "bubble" -> List.of("BUBBLE");
            case "both" -> List.of("TABULAR", "BUBBLE");
            default -> throw error("invalid-view", mode);
        };
        index(chart, List.of());
        if (views.contains("TABULAR")) {
            tabular();
            sheets.addAll(tables);
        }
        if (views.contains("BUBBLE")) {
            bubbles();
            sheets.addAll(bubbles);
        }
    }

    static String text(String raw) {
        return raw.strip().replaceAll("(?U)\\s+", " ");
    }

    static double number(JsonNode value) {
        try {
            double result = decimal(value.asText()).doubleValue();
            if (!Double.isFinite(result) || Math.abs(result) > 100000000) {
                throw new NumberFormatException();
            }
            return result;
        } catch (NumberFormatException e) {
            throw error("invalid-layout", "Expected a finite coordinate");
        }
    }

    static BigDecimal decimal(String text) {
        return new BigDecimal(text.strip());
    }

    static String plain(double number) {
        return BigDecimal.valueOf(number).stripTrailingZeros().toPlainString();
    }

    static JsonNode attrs(JsonNode raw) {
        return raw.path("other_attributes");
    }

    static List<String> aliases(String axis) {
        var capital = axis.toUpperCase(Locale.ROOT);
        return List.of("position_" + axis, "POSITION_" + capital, "position" + capital, "pos_" + axis, "pos" + capital);
    }

    static BigDecimal coordinate(JsonNode raw, String axis) {
        var attrs = attrs(raw);
        var numbers = new ArrayList<BigDecimal>();
        try {
            for (String alias : aliases(axis)) {
                if (attrs.has(alias)) {
                    numbers.add(decimal(attrs.path(alias).asText()));
                }
            }
            var legacy = attrs.path("position");
            if (legacy.isObject()) {
                numbers.add(decimal(legacy.path(axis).asText()));
            } else if (legacy.isTextual()) {
                var parts = legacy.asText().split(",", -1);
                if (parts.length != 2) {
                    throw new NumberFormatException();
                }
                numbers.add(decimal(parts[axis.equals("x") ? 0 : 1]));
            }
            if (numbers.isEmpty()) {
                return null;
            }
            var first = numbers.get(0);
            if (numbers.stream().anyMatch(value -> first.compareTo(value) != 0)
                    || first.abs().compareTo(BigDecimal.valueOf(100000000)) > 0) {
                throw new NumberFormatException();
            }
            return first;
        } catch (NumberFormatException e) {
            throw error("invalid-layout", "Invalid or conflicting " + axis + " position");
        }
    }

    static ObjectNode metadata(JsonNode host, String key, ObjectNode fallback) {
        var value = attrs(host).path(key);
        ObjectNode result;
        if (value.isMissingNode()) {
            result = fallback;
        } else if (value.isTextual()) {
            result = parse(value.asText().getBytes(StandardCharsets.UTF_8));
        } else {
            result = requireObject(value, key);
        }
        if (!result.path("version").asText().equals("1")) {
            throw error("invalid-layout", "Expected version 1 " + key);
        }
        return result;
    }

    static List<JsonNode> items(JsonNode owner, String key) {
        var array = owner.path(key);
        if (!array.isArray()) {
            return List.of();
        }
        List<JsonNode> result = new ArrayList<>();
        array.forEach(result::add);
        return result;
    }

    private static List<Child> children(JsonNode owner) {
        Map<String, ArrayDeque<Child>> byKind = new LinkedHashMap<>();
        for (String kind : KINDS) {
            var queue = new ArrayDeque<Child>();
            var nested = items(owner, kind);
            for (int i = 0; i < nested.size(); i++) {
                queue.add(new Child(kind, i, nested.get(i)));
            }
            byKind.put(kind, queue);
        }
        List<Child> ordered = new ArrayList<>();
        var order = owner.has("state_order") ? owner.path("state_order") : owner.path("region_order");
        if (order.isArray()) {
            for (JsonNode name : order) {
                var queue = byKind.get(name.asText());
                if (queue == null || queue.isEmpty()) {
                    throw error("invalid-chart", "Invalid structural order");
                }
                ordered.add(queue.removeFirst());
            }
        }
        for (var rest : byKind.values()) {
            ordered.addAll(rest);
        }
        return ordered;
    }

    private Sheet index(JsonNode node, List<String> scope) {
        var children = children(node);
        if (children.isEmpty() && !scope.isEmpty()) {
            return null;
        }
        boolean hasAuthored = children.stream().anyMatch(child -> !attrs(child.raw).isEmpty()
                || items(child.raw, "transition").stream().anyMatch(transition -> attrs(transition).has(DRAWING)));
        int limit = hasAuthored ? Math.max(8, children.size()) : 8;
        List<Sheet> pages = new ArrayList<>();
        List<State> local = new ArrayList<>();
        for (int i = 0; i < children.size(); i++) {
            var child = children.get(i);
            int slot = i % limit;
            if (slot == 0) {
                String caption = scope.isEmpty() ? "Overview" : text(String.join(" / ", scope));
                if (!pages.isEmpty()) {
                    caption += " · " + (pages.size() + 1);
                }
                pages.add(addBubble(caption));
            }
            String id = child.raw.path("id").asText("");
            List<String> path = new ArrayList<>(scope);
            path.add(id.isEmpty() ? "@" + child.kind + ":" + child.ordinal : id);
            double[] position = {258 + slot % 3 * 244, 74 + slot / 3 * 160};
            List<String> axes = new ArrayList<>();
            for (int axis = 0; axis < AXES.size(); axis++) {
                try {
                    BigDecimal authored = coordinate(child.raw, AXES.get(axis));
                    if (authored != null) {
                        position[axis] = authored.doubleValue();
                    }
                    axes.add(AXES.get(axis));
                } catch (IllegalArgumentException e) {
                    diagnostics.add(String.join(" / ", path) + ": " + e.getMessage());
                }
            }
            State state = new State(key("S", states.size() + 1, 4), path, child.kind, child.raw,
                    new Point(position[0], position[1]), axes, pages.get(pages.size() - 1));
            states.add(state);
            local.add(state);
            if (!id.isEmpty()) {
                byId.computeIfAbsent(id, ignored -> new ArrayList<>()).add(state);
            }
        }
        if (pages.isEmpty()) {
            pages.add(addBubble("Overview"));
        }
        for (State child : local) {
            child.detail = index(child.raw, child.path);
        }
        return pages.get(0);
    }

    private Sheet addBubble(String caption) {
        Sheet sheet = new Sheet(key("B-", bubbles.size() + 1, 3), "BUBBLE", title + " · " + caption);
        bubbles.add(sheet);
        return sheet;
    }

    private static String key(String base, int number, int width) {
        return base + String.format(Locale.ROOT, "%0" + width + "d", number);
    }

    private State target(Branch branch) {
        var matches = byId.getOrDefault(branch.targetId, List.of());
        if (matches.size() == 1) {
            return matches.get(0);
        }
        diagnostics.add(branch.source.title() + ": target '" + branch.targetId + "' is missing or ambiguous.");
        return null;
    }

    private static String event(JsonNode transition) {
        var event = transition.path("event").asText("");
        return event.isEmpty() ? "(automatic)" : text(event);
    }

    private static String invoke(JsonNode invocation) {
        return text(invocation.path("src").asText(invocation.path("srcexpr").asText("(inline or host supplied)")));
    }

    private static List<String> targets(JsonNode transition) {
        return items(transition, "target").stream().map(JsonNode::asText).toList();
    }

    private static List<Branch> branches(State source, int ordinal, JsonNode transition, List<String> targets) {
        List<Branch> result = new ArrayList<>();
        for (int i = 0; i < targets.size(); i++) {
            result.add(new Branch(source, ordinal, i, targets.get(i), transition));
        }
        return result;
    }

    private static ObjectNode observation(String kind, Box box, String caption) {
        return object("kind", kind, "values", object("origin", new Point(box.x, box.y).json(),
                "size", array(box.width, box.height), "caption", caption));
    }

    private List<Row> rows() {
        List<Row> result = new ArrayList<>();
        for (State state : states) {
            var kind = state.kind.substring(0, 1).toUpperCase(Locale.ROOT) + state.kind.substring(1);
            result.add(new Row(state.key, List.of(state.key, text(state.title()),
                    coordinateCell(state, "x", state.origin.x), coordinateCell(state, "y", state.origin.y),
                    kind, "", ""), state, List.of()));
            int ordinal = 0;
            for (JsonNode transition : items(state.raw, "transition")) {
                var key = key("T-" + state.key + "-", ordinal + 1, 3);
                var targets = targets(transition);
                result.add(new Row(key, List.of(key, text(state.title()) + " · " + (ordinal + 1), "", "",
                        event(transition), text(transition.path("cond").asText("")),
                        targets.isEmpty() ? "Stays in source" : text(String.join(", ", targets))),
                        null, branches(state, ordinal, transition, targets)));
                ordinal++;
            }
            int index = 0;
            for (JsonNode invocation : items(state.raw, "invoke")) {
                var key = key("I-" + state.key + "-", ++index, 3);
                result.add(new Row(key, List.of(key, text(state.title()), "", "", "Invoke", "", invoke(invocation)),
                        null, List.of()));
            }
        }
        return result;
    }

    private static String coordinateCell(State state, String axis, double fallback) {
        if (!state.axes.contains(axis)) {
            return "";
        }
        var value = coordinate(state.raw, axis);
        return value == null ? plain(fallback) : value.stripTrailingZeros().toPlainString();
    }

    private void tabular() {
        var rows = rows();
        var saved = metadata(chart, TABLE_LAYOUT, object("version", 1, "tables", object())).path("tables");
        if (!saved.isObject()) {
            throw error("invalid-layout", "Expected table layout inventory");
        }
        List<Reference> references = new ArrayList<>();
        for (int offset = 0; offset < Math.max(1, rows.size()); offset += 12) {
            var key = key("T-", tables.size() + 1, 3);
            var sheet = new Sheet(key, "TABULAR", title + " · Transition table " + (tables.size() + 1));
            tables.add(sheet);
            Map<String, List<String>> values = new LinkedHashMap<>();
            values.put("ID", HEADER);
            var coordinates = array();
            var captions = object();
            captions.set("ID", captions(HEADER, Set.of()));
            for (Row row : rows.subList(offset, Math.min(rows.size(), offset + 12))) {
                values.put(row.key, row.values);
                row.branches.forEach(branch -> references.add(new Reference(sheet, row.key, branch)));
                Set<Integer> editable = new HashSet<>();
                if (row.state != null) {
                    row.state.table = sheet;
                    for (String axis : row.state.axes) {
                        int column = axis.equals("x") ? 2 : 3;
                        coordinates.add(object("state", row.state.path, "axis", axis, "row", row.key,
                                "column", column, "baseline", row.values.get(column)));
                        editable.add(column);
                    }
                }
                captions.set(row.key, captions(row.values, editable));
            }
            var heights = object();
            values.keySet().forEach(id -> heights.put(id, id.equals("ID") ? 34 : 44));
            var defaults = object("origin", new Point(0, 0).json(), "column_widths", WIDTHS,
                    "row_order", values.keySet(), "row_heights", heights);
            var layout = tableLayout(key, saved.path(key), defaults, values.keySet());
            Box bounds = new Box(Point.read(layout.path("origin")), sum(layout.path("column_widths")),
                    sum(layout.path("row_heights")));
            sheet.marks.add(new Mark("GRID-" + key, "TABLE", object("table", key),
                    object("kind", "table", "values", layout, "coordinate_cells", coordinates, "captions", captions),
                    bounds, "table", "", null, null, List.of(), values));
        }
        for (var reference : references) {
            var target = target(reference.branch);
            if (target != null && target.table != null && target.table != reference.sheet) {
                pair(reference.sheet, target.table, reference.branch, target, object(), null, reference.row, false);
            }
        }
    }

    private static ObjectNode captions(List<String> row, Set<Integer> editable) {
        var captions = object();
        for (int i = 1; i < row.size(); i++) {
            if (!editable.contains(i)) {
                captions.put(Integer.toString(i), row.get(i));
            }
        }
        return captions;
    }

    private ObjectNode tableLayout(String key, JsonNode saved, ObjectNode defaults, Set<String> rows) {
        if (!saved.isObject()) {
            return defaults;
        }
        var candidate = defaults.deepCopy();
        saved.fields().forEachRemaining(item -> {
            if (candidate.has(item.getKey())) {
                candidate.set(item.getKey(), item.getValue());
            }
        });
        try {
            Point.read(candidate.path("origin"));
            var order = strings(candidate.path("row_order"), "row order");
            var heights = candidate.path("row_heights");
            var widths = candidate.path("column_widths");
            if (order.size() != rows.size() || !rows.equals(new HashSet<>(order)) || !heights.isObject()
                    || heights.size() != rows.size() || rows.stream().anyMatch(id -> !heights.has(id))
                    || !widths.isArray() || widths.size() != WIDTHS.length) {
                throw error("invalid-layout", "Saved table layout does not match the rendered rows and columns");
            }
            for (var dimensions : List.of(heights, widths)) {
                for (var dimension : dimensions) {
                    if (number(dimension) <= 0) {
                        throw error("invalid-layout", "Saved table layout needs positive dimensions");
                    }
                }
            }
            return candidate;
        } catch (IllegalArgumentException e) {
            diagnostics.add(key + ": " + e.getMessage());
            return defaults;
        }
    }

    private static double sum(JsonNode values) {
        double result = 0;
        for (JsonNode value : values) {
            result += number(value);
        }
        return result;
    }

    private void bubbles() {
        for (State state : states) {
            int ordinal = 0;
            for (JsonNode transition : items(state.raw, "transition")) {
                var targets = targets(transition);
                if (targets.isEmpty()) {
                    caption(state.bubble, "STAY-" + state.key + "-" + ordinal,
                            object("state", state.path, "transition", ordinal), event(transition) + " · stays",
                            new Point(state.origin.x, state.origin.y + STATE_HEIGHT + ordinal * 18), null);
                } else {
                    var drawing = metadata(transition, DRAWING, object("version", 1, "branches", array()));
                    for (Branch branch : branches(state, ordinal, transition, targets)) {
                        var target = target(branch);
                        if (target == null) {
                            continue;
                        }
                        var matches = items(drawing, "branches").stream()
                                .filter(item -> branch.targetId.equals(item.path("target").asText())).toList();
                        if (matches.size() > 1) {
                            throw error("invalid-layout", "Duplicate authored drawing branch");
                        }
                        JsonNode authored = matches.isEmpty() ? object() : matches.get(0);
                        drawBranch(branch, target, authored,
                                targets.stream().filter(branch.targetId::equals).count() == 1);
                    }
                }
                ordinal++;
            }
            int index = 0;
            for (JsonNode invocation : items(state.raw, "invoke")) {
                caption(state.bubble, "INVOKE-" + state.key + "-" + (++index), object("state", state.path, "invoke", index),
                        "Invoke · " + invoke(invocation),
                        new Point(state.origin.x, state.origin.y + STATE_HEIGHT + 19 + 20 * index), null);
            }
        }
        for (State state : states) {
            var bounds = new Box(state.origin, STATE_WIDTH, STATE_HEIGHT);
            var caption = text(state.id());
            var observation = observation("state", bounds, caption);
            ((ObjectNode) observation.path("values")).set("axes", array(state.axes.toArray()));
            state.bubble.marks.add(new Mark(state.key, "STATE", object("state", state.path),
                    observation, bounds, state.kind, caption, state.detail, null, List.of(), Map.of()));
        }
    }

    private static void caption(Sheet sheet, String key, ObjectNode host, String text, Point origin, ObjectNode seed) {
        var bounds = new Box(origin, 220, 22);
        var observation = observation(seed == null ? "caption" : "label", bounds, text);
        if (seed != null) {
            observation.set("seed", seed);
        }
        sheet.marks.add(new Mark(key, "LABEL", host, observation, bounds, "text", text));
    }

    private static ObjectNode straight(Point start, Point end) {
        return object("start", start.json(), "segments", array(object("kind", "line", "end", end.json())),
                "from", "free", "to", "free");
    }

    private static ObjectNode loop(double x, double y) {
        return object("start", new Point(x + 132, y).json(), "segments",
                array(object("kind", "cubic", "first", new Point(x + 184, y - 86).json(),
                        "second", new Point(x + 20, y - 86).json(), "end", new Point(x + 72, y).json())),
                "from", "free", "to", "free");
    }

    private void drawBranch(Branch branch, State target, JsonNode authored, boolean editable) {
        State source = branch.source;
        var from = source.origin;
        var to = target.origin;
        var label = event(branch.transition);
        var guard = text(branch.transition.path("cond").asText(""));
        if (!guard.isEmpty()) {
            label += " [" + guard + "]";
        }
        if (source.bubble == target.bubble) {
            var sheets = object("local", source.owner());
            ObjectNode path;
            if (source == target) {
                path = loop(from.x, from.y);
            } else if (Math.abs(to.x - from.x) <= Math.abs(to.y - from.y)) {
                path = straight(new Point(from.x + STATE_WIDTH / 2.0, from.y + (to.y > from.y ? STATE_HEIGHT : 0)),
                        new Point(to.x + STATE_WIDTH / 2.0, to.y + (to.y > from.y ? 0 : STATE_HEIGHT)));
            } else {
                path = straight(new Point(from.x + (to.x > from.x ? STATE_WIDTH : 0), from.y + STATE_HEIGHT / 2.0),
                        new Point(to.x + (to.x > from.x ? 0 : STATE_WIDTH), to.y + STATE_HEIGHT / 2.0));
            }
            drawPart(source.bubble, branch, "local", sheets, authored.path("local"), path, label, editable);
            return;
        }
        var sheets = object("outgoing", source.owner(), "incoming", target.owner());
        var ends = pair(source.bubble, target.bubble, branch, target, authored, sheets, null, editable);
        drawPart(source.bubble, branch, "outgoing", sheets, authored.path("outgoing"),
                straight(new Point(from.x + STATE_WIDTH, from.y + STATE_HEIGHT / 2.0), ends.outgoing), label, editable);
        drawPart(target.bubble, branch, "incoming", sheets, authored.path("incoming"),
                straight(ends.incoming, new Point(to.x, to.y + STATE_HEIGHT / 2.0)), "", editable);
    }

    private static List<Command> commands(JsonNode path) {
        List<Command> result = new ArrayList<>();
        result.add(command("moveTo", path, "start"));
        for (var segment : items(path, "segments")) {
            result.add(switch (segment.path("kind").asText()) {
                case "line" -> command("lnTo", segment, "end");
                case "cubic" -> command("cubicBezTo", segment, "first", "second", "end");
                default -> throw error("invalid-layout", "Only line and cubic segments are supported");
            });
        }
        if (result.size() == 1) {
            throw error("invalid-layout", "A route needs a segment");
        }
        return result;
    }

    private static Command command(String name, JsonNode owner, String... keys) {
        return new Command(name, Arrays.stream(keys).map(key -> new RoutePoint(key, Point.read(owner.path(key)))).toList());
    }

    private static boolean sheetMatches(JsonNode half, ObjectNode sheets, String direction) {
        var owner = half.path("sheet");
        var configured = sheets.path(direction);
        return owner.equals(configured) || (owner.isMissingNode() && configured.isNull());
    }

    private void drawPart(Sheet sheet, Branch branch, String direction, ObjectNode sheets, JsonNode authored,
                          ObjectNode fallback, String label, boolean editable) {
        JsonNode path = authored.path("path").isObject() ? authored.path("path") : fallback;
        List<Command> commands;
        try {
            if (authored.isObject() && !sheetMatches(authored, sheets, direction)) {
                throw error("invalid-layout", "The authored drawing uses another sheet");
            }
            commands = commands(path);
        } catch (IllegalArgumentException e) {
            diagnostics.add(branch.source.title() + ", transition " + (branch.ordinal + 1) + ": " + e.getMessage());
            path = fallback;
            commands = commands(path);
            editable = false;
        }
        double minX = Double.POSITIVE_INFINITY, minY = Double.POSITIVE_INFINITY;
        double maxX = Double.NEGATIVE_INFINITY, maxY = Double.NEGATIVE_INFINITY;
        ObjectNode flattened = object();
        List<String> operations = new ArrayList<>();
        for (int i = 0; i < commands.size(); i++) {
            var command = commands.get(i);
            operations.add(command.operation);
            for (RoutePoint value : command.points) {
                var point = value.point;
                minX = Math.min(minX, point.x);
                minY = Math.min(minY, point.y);
                maxX = Math.max(maxX, point.x);
                maxY = Math.max(maxY, point.y);
                var prefix = i == 0 ? value.key : (i - 1) + "." + value.key;
                flattened.put(prefix + ".x", point.x);
                flattened.put(prefix + ".y", point.y);
            }
        }
        var key = sheet.key + "-" + branch.source.key + "-" + branch.ordinal + "-" + branch.targetIndex
                + "-" + direction.toUpperCase(Locale.ROOT);
        var observation = editable ? object("kind", "route",
                "values", object("commands", operations, "points", flattened),
                "seed", object("sheets", sheets, "geometry", path)) : object();
        var bounds = new Box(minX, minY, Math.max(maxX - minX, 1), Math.max(maxY - minY, 1));
        sheet.marks.add(0, new Mark("ROUTE-" + key, "ROUTE", branch.host(direction), observation,
                bounds, "route", "", null, null, commands, Map.of()));
        if (!label.isEmpty()) {
            Point position = authored.path("label").isObject() ? Point.read(authored.path("label"))
                    : new Point((minX + maxX) / 2 - 45, minY - 24);
            var seed = editable && direction.equals("outgoing")
                    ? object("sheets", sheets, "geometry", position.json()) : null;
            caption(sheet, "LABEL-" + key, branch.host(direction), label, position, seed);
        }
    }

    private TagEnds pair(Sheet source, Sheet destination, Branch branch, State target, JsonNode authored,
                         ObjectNode sheets, String row, boolean editable) {
        var key = "PAIR-" + (row == null ? "B" : "T") + "-" + branch.source.key + "-"
                + branch.ordinal + "-" + branch.targetIndex;
        var out = "OUT-" + key;
        var in = "IN-" + key;
        pairs.set(key, array(out, in));
        return new TagEnds(
                tag(source, destination, branch, authored, sheets, row, editable, key, out, "To " + target.id(), false),
                tag(destination, source, branch, authored, sheets, row, editable, key, in, "From " + branch.source.id(), true));
    }

    private static Point tag(Sheet sheet, Sheet peer, Branch branch, JsonNode authored, ObjectNode sheets,
                             String row, boolean editable, String pair, String key, String caption, boolean incoming) {
        var direction = incoming ? "incoming" : "outgoing";
        int count = sheet.tags.merge(direction, 1, Integer::sum) - 1;
        int lane = count / 16;
        int slot = count % 16;
        double width = TAG_WIDTH, height = TAG_HEIGHT, spin = 0;
        double x = incoming ? -lane * (width + 8) : FRAME_WIDTH - width + lane * (width + 8);
        double y = 20 + slot * (height + 6);
        if (row != null) {
            var table = sheet.marks.get(0).box;
            x = table.x + table.width + 20 + (2 * lane + (incoming ? 1 : 0)) * (width + 8);
            y = table.y + slot * (height + 5);
            caption = row + " · " + caption;
        }
        var half = authored.path(direction);
        var geometry = half.path("tag");
        if (sheets != null && geometry.isObject() && sheetMatches(half, sheets, direction)) {
            var origin = Point.read(geometry.path("origin"));
            x = origin.x;
            y = origin.y;
            width = number(geometry.path("width"));
            height = number(geometry.path("height"));
            spin = number(geometry.path("rotation"));
            if (width <= 0 || height <= 0 || spin < 0 || spin >= 360) {
                throw error("invalid-layout", "Invalid tag dimensions or rotation");
            }
        }
        var bounds = new Box(x, y, width, height);
        caption = text(caption);
        var observation = observation(editable ? "tag" : "caption", bounds, caption);
        ((ObjectNode) observation.path("values")).put("rotation", spin);
        if (editable) {
            observation.set("seed", object("sheets", sheets, "geometry",
                    object("origin", new Point(x, y).json(), "width", width, "height", height, "rotation", spin)));
        }
        sheet.marks.add(new Mark(key, incoming ? "INPUT" : "OUTPUT", branch.host(direction), observation,
                bounds, "tag", caption, peer, pair, List.of(), Map.of()));
        double angle = Math.toRadians(spin);
        double radius = width / 2 * (incoming ? 1 : -1);
        return new Point(x + width / 2 + radius * Math.cos(angle), y + height / 2 + radius * Math.sin(angle));
    }
}
