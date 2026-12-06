/*
 * Agent Name: java-pptx-geometry
 *
 * Part of the scjson project.
 * Developed by Softoboros Technology Inc.
 * Licensed under the BSD 1-Clause License.
 */
package com.softobros;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.math.BigDecimal;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import org.w3c.dom.Element;
import org.w3c.dom.Node;

import static com.softobros.PptxPackage.*;
import static com.softobros.PptxScene.*;
import static com.softobros.PptxWriter.EMU_PER_PX;

/** Recovers native editable observations in the coordinate frame carried by each sheet. */
final class PptxGeometry {
    private static final double TOLERANCE = 0.01 / 0.75;
    private static final Map<String, List<String>> OPERATIONS = Map.of(
            "moveTo", List.of("start"), "lnTo", List.of("end"), "cubicBezTo", List.of("first", "second", "end"));

    private PptxGeometry() {}

    record Matrix(double a, double b, double c, double d, double x, double y) {
        Matrix compose(Matrix rhs) {
            return new Matrix(a * rhs.a + c * rhs.b, b * rhs.a + d * rhs.b,
                    a * rhs.c + c * rhs.d, b * rhs.c + d * rhs.d,
                    a * rhs.x + c * rhs.y + x, b * rhs.x + d * rhs.y + y);
        }

        Matrix invert() {
            double det = a * d - b * c;
            if (Math.abs(det) < 1e-12) {
                throw error("Singular sheet frame");
            }
            return new Matrix(d / det, -b / det, -c / det, a / det,
                    (c * y - d * x) / det, (b * x - a * y) / det);
        }

        Point map(double px, double py) {
            return new Point(a * px + c * py + x, b * px + d * py + y);
        }
    }

    private record Transform(Matrix matrix, double width, double height) {}
    record Field(String chart, String kind, ArrayNode owner, String name) {
        ObjectNode json() {
            return object("chart", chart, "kind", kind, "owner", owner, "name", name);
        }
    }
    record Observed(Field field, JsonNode actual, JsonNode atExport, boolean physical, JsonNode seed) {}

    private static boolean flip(Element node, String key) {
        return Set.of("1", "true").contains(node.getAttribute(key));
    }

    private static long raw(Element node, String key) {
        if (node == null) {
            throw error("Missing native transform", key);
        }
        try {
            return Long.parseLong(node.getAttribute(key));
        } catch (NumberFormatException e) {
            throw error("Invalid native transform", key);
        }
    }

    private static Point pair(Element node, String type, String x, String y) {
        var helper = child(node, A, type);
        return new Point(raw(helper, x) / (double) EMU_PER_PX, raw(helper, y) / (double) EMU_PER_PX);
    }

    private static Transform transform(Element element, boolean group) {
        var node = child(child(element, P, group ? "grpSpPr" : "spPr"), A, "xfrm");
        if (node == null) {
            node = child(element, P, "xfrm");
        }
        if (node == null) {
            throw error("Missing native object transform");
        }
        var origin = pair(node, "off", "x", "y");
        var extents = pair(node, "ext", "cx", "cy");
        double w = extents.x(), h = extents.y();
        double rotation = node.hasAttribute("rot") ? Math.toRadians(raw(node, "rot") / 60000.0) : 0;
        double sine = Math.sin(rotation), cosine = Math.cos(rotation);
        int fx = flip(node, "flipH") ? -1 : 1;
        int fy = flip(node, "flipV") ? -1 : 1;
        double a = cosine * fx, b = sine * fx, c = -sine * fy, d = cosine * fy;
        var matrix = new Matrix(a, b, c, d, origin.x() + (w - a * w - c * h) / 2,
                origin.y() + (h - b * w - d * h) / 2);
        if (group) {
            var sub = pair(node, "chOff", "x", "y");
            var size = pair(node, "chExt", "cx", "cy");
            if (Math.min(size.x(), size.y()) <= 0) {
                throw error("Singular enclosing group");
            }
            double sx = w / size.x(), sy = h / size.y();
            matrix = matrix.compose(new Matrix(sx, 0, 0, sy, -sub.x() * sx, -sub.y() * sy));
        }
        return new Transform(matrix, w, h);
    }

    private static Transform nativeTransform(Element shape) {
        var own = transform(shape, false);
        var matrix = own.matrix;
        for (Element group = parent(shape); group != null; group = parent(group)) {
            if (named(group, P, "grpSp")) {
                matrix = transform(group, true).matrix.compose(matrix);
            }
        }
        return new Transform(matrix, own.width, own.height);
    }

    static Matrix frame(Element element, JsonNode dimensions) {
        if (!dimensions.isArray() || dimensions.size() != 2) {
            throw error("Invalid sheet-frame dimensions");
        }
        var t = nativeTransform(element);
        double width = number(dimensions.path(0)), height = number(dimensions.path(1));
        if (Math.min(Math.min(width, height), Math.min(t.width, t.height)) <= 0) {
            throw error("Singular sheet frame");
        }
        return t.matrix.compose(new Matrix(t.width / width, 0, 0, t.height / height, 0, 0)).invert();
    }

    static boolean changed(JsonNode actual, JsonNode expected, boolean physical) {
        if (actual != null && expected != null && actual.isNumber() && expected.isNumber()) {
            return physical ? Math.abs(actual.asDouble() - expected.asDouble()) > TOLERANCE
                    : actual.decimalValue().compareTo(expected.decimalValue()) != 0;
        }
        if (actual != null && expected != null && actual.isObject() && expected.isObject()) {
            if (actual.size() != expected.size()) {
                return true;
            }
            var fields = actual.fields();
            while (fields.hasNext()) {
                var item = fields.next();
                if (changed(item.getValue(), expected.get(item.getKey()), physical)) {
                    return true;
                }
            }
            return false;
        }
        if (actual != null && expected != null && actual.isArray() && expected.isArray()) {
            if (actual.size() != expected.size()) {
                return true;
            }
            for (int index = 0; index < actual.size(); index++) {
                if (changed(actual.get(index), expected.get(index), physical)) {
                    return true;
                }
            }
            return false;
        }
        return !java.util.Objects.equals(actual, expected);
    }

    private static String caption(Element element) {
        var text = new StringBuilder();
        descendants(element, A, "t").forEach(run -> text.append(run.getTextContent()));
        return text.toString();
    }

    private static double round(double value) {
        return Math.rint(value * 1e8) / 1e8;
    }

    private static ArrayNode branchOwner(JsonNode host) {
        return array(requireArray(host.get("source"), "transition source"), host.path("transition").asInt(-1),
                host.path("target").asInt(-1), string(host.get("target_id"), "target"),
                string(host.get("direction"), "direction"));
    }

    static List<Observed> measure(Binding binding, JsonNode observation, Matrix frame, List<String> issues) {
        var descriptor = binding.descriptor();
        var host = descriptor.path("host");
        var chart = descriptor.path("chart").asText();
        var kind = observation.path("kind").asText();
        var values = observation.path("values");
        var shape = binding.shape();
        if (values.has("caption") && !caption(shape).equals(values.path("caption").asText())) {
            issues.add("Chart-derived caption changed.");
        }
        if (kind.equals("caption")) {
            return List.of();
        }
        var nativeObject = nativeTransform(shape);
        double w = nativeObject.width, h = nativeObject.height;
        var local = frame.compose(nativeObject.matrix);
        var seed = observation.get("seed");
        if (kind.equals("route")) {
            return route(chart, host, shape, local, w, h, values, seed);
        }
        double sx = Math.hypot(local.a, local.b);
        double sy = Math.hypot(local.c, local.d);
        double angle = Math.toRadians(values.has("rotation") ? number(values.path("rotation")) : 0);
        double c = Math.cos(angle), s = Math.sin(angle);
        if (Math.min(sx, sy) <= 0 || Math.abs(local.a / sx - c) > 1e-6 || Math.abs(local.b / sx - s) > 1e-6
                || Math.abs(local.c / sy + s) > 1e-6 || Math.abs(local.d / sy - c) > 1e-6) {
            throw error("The object changes orientation relative to its sheet");
        }
        var origin = new Point(round(local.x + (local.a * w + local.c * h - sx * w) / 2),
                round(local.y + (local.b * w + local.d * h - sy * h) / 2)).json();
        if (values.has("size") && changed(array(round(w * sx), round(h * sy)), values.get("size"), true)) {
            throw error("The object changes size relative to its sheet");
        }
        if (kind.equals("table")) {
            return table(chart, host, shape, observation, origin, local, issues);
        }
        var axes = switch (kind) {
            case "state" -> values.has("axes") ? strings(values.get("axes"), "axes") : AXES;
            case "label", "tag" -> AXES;
            default -> throw error("Unsupported editable object kind", kind);
        };
        var owner = kind.equals("state") ? requireArray(host.get("state"), "state") : branchOwner(host);
        List<Observed> result = new ArrayList<>();
        for (String axis : axes) {
            if (!AXES.contains(axis)) {
                throw error("Unknown coordinate axis");
            }
            result.add(new Observed(new Field(chart, kind, owner, axis), origin.get(axis),
                    values.path("origin").get(axis), true, seed));
        }
        return result;
    }

    private static List<Observed> route(String chart, JsonNode host, Element shape, Matrix local,
                                        double w, double h, JsonNode values, JsonNode seed) {
        var paths = descendants(shape, A, "path");
        if (paths.size() != 1) {
            throw error("Expected one editable freeform path");
        }
        var path = paths.get(0);
        double pathWidth = raw(path, "w"), pathHeight = raw(path, "h");
        if (Math.min(pathWidth, pathHeight) <= 0) {
            throw error("Invalid freeform coordinate extent");
        }
        var op = array();
        var points = object();
        for (Node child = path.getFirstChild(); child != null; child = child.getNextSibling()) {
            if (!(child instanceof Element element)) {
                continue;
            }
            var kind = element.getLocalName();
            var vertices = children(element, A, "pt");
            var names = OPERATIONS.get(kind);
            if (!A.equals(element.getNamespaceURI()) || names == null || names.size() != vertices.size()
                    || (op.isEmpty() != kind.equals("moveTo"))) {
                throw error("Unsupported freeform segment sequence");
            }
            for (int i = 0; i < names.size(); i++) {
                var key = op.isEmpty() ? names.get(i) : (op.size() - 1) + "." + names.get(i);
                var pt = local.map(raw(vertices.get(i), "x") * w / pathWidth,
                        raw(vertices.get(i), "y") * h / pathHeight);
                points.put(key + ".x", round(pt.x()));
                points.put(key + ".y", round(pt.y()));
            }
            op.add(kind);
        }
        var expected = values.path("points");
        if (!op.equals(values.path("commands")) || expected.size() != points.size()) {
            throw error("The route changes its segment sequence");
        }
        var owner = branchOwner(host);
        List<Observed> result = new ArrayList<>();
        points.fields().forEachRemaining(point -> {
            if (!expected.has(point.getKey())) {
                throw error("The route changes its segment sequence");
            }
            result.add(new Observed(new Field(chart, "route", owner, point.getKey()),
                    point.getValue(), expected.get(point.getKey()), true, seed));
        });
        return result;
    }

    private static List<Observed> table(String chart, JsonNode host, Element shape, JsonNode observation,
                                        ObjectNode origin, Matrix local, List<String> issues) {
        var nativeTables = descendants(shape, A, "tbl");
        if (nativeTables.size() != 1) {
            throw error("Expected one editable native table");
        }
        var table = nativeTables.get(0);
        var widths = array();
        children(child(table, A, "tblGrid"), A, "gridCol").forEach(column ->
                widths.add(round(raw(column, "w") / (double) EMU_PER_PX * local.a)));
        var heights = object();
        Map<String, List<Element>> rows = new LinkedHashMap<>();
        for (var row : children(table, A, "tr")) {
            var cells = children(row, A, "tc");
            if (cells.isEmpty() || cells.size() != widths.size()) {
                throw error("Unexpected native table cell count");
            }
            var key = caption(cells.get(0)).strip();
            if (key.isEmpty() || rows.putIfAbsent(key, cells) != null) {
                throw error("Missing or duplicate native table row identity");
            }
            heights.put(key, round(raw(row, "h") / (double) EMU_PER_PX * local.d));
        }
        var values = observation.path("values");
        var baselineOrder = strings(values.get("row_order"), "row order");
        if (!rows.keySet().equals(new HashSet<>(baselineOrder)) || baselineOrder.size() != rows.size()
                || widths.size() != values.path("column_widths").size()) {
            throw error("The native table no longer covers the reviewed rows and columns");
        }
        observation.path("captions").fields().forEachRemaining(row -> {
            var cells = rows.get(row.getKey());
            if (cells == null) {
                throw error("Invalid caption row mapping", row.getKey());
            }
            var columns = row.getValue().fields();
            while (columns.hasNext()) {
                var cell = columns.next();
                int column = Integer.parseInt(cell.getKey());
                if (column <= 0 || column >= widths.size()) {
                    throw error("Invalid caption column mapping", cell.getKey());
                }
                if (!caption(cells.get(column)).equals(cell.getValue().asText())) {
                    issues.add("Chart-derived table text changed in " + row.getKey() + ".");
                    break;
                }
            }
        });
        var layout = object("origin", origin, "row_order", rows.keySet(), "column_widths", widths, "row_heights", heights);
        var owner = array(string(host.get("table"), "table ID"));
        List<Observed> result = new ArrayList<>();
        layout.fields().forEachRemaining(entry -> {
            var key = entry.getKey();
            result.add(new Observed(new Field(chart, "table", owner, key), entry.getValue(),
                    values.get(key), !key.equals("row_order"), null));
        });
        for (var entry : items(observation, "coordinate_cells")) {
            String row = string(entry.get("row"), "coordinate row");
            String axis = string(entry.get("axis"), "coordinate axis");
            int column = entry.path("column").asInt(-1);
            if (!rows.containsKey(row) || !AXES.contains(axis) || column <= 0 || column >= widths.size()) {
                throw error("Invalid coordinate cell mapping");
            }
            BigDecimal actual;
            try {
                actual = decimal(caption(rows.get(row).get(column)));
                if (actual.abs().compareTo(BigDecimal.valueOf(100000000)) > 0) {
                    throw new NumberFormatException();
                }
            } catch (NumberFormatException e) {
                issues.add("Invalid " + axis + " coordinate in row " + row + ".");
                continue;
            }
            BigDecimal baseline = decimal(entry.path("baseline").asText());
            var state = requireArray(entry.get("state"), "state");
            result.add(new Observed(new Field(chart, "state", state, axis),
                    array(actual).get(0), array(baseline).get(0), false, null));
        }
        return result;
    }
}
