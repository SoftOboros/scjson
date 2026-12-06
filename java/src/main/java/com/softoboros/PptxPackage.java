/*
 * Agent Name: java-pptx-package
 *
 * Part of the scjson project.
 * Developed by Softoboros Technology Inc.
 * Licensed under the BSD 1-Clause License.
 */
package com.softobros;

import com.fasterxml.jackson.core.JsonParser;
import com.fasterxml.jackson.databind.DeserializationFeature;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.net.URI;
import java.nio.file.Files;
import java.nio.file.Path;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Base64;
import java.util.Collections;
import java.util.HashSet;
import java.util.HexFormat;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.regex.Pattern;
import java.util.zip.ZipEntry;
import java.util.zip.ZipFile;
import java.util.zip.ZipOutputStream;
import javax.xml.XMLConstants;
import javax.xml.parsers.DocumentBuilderFactory;
import javax.xml.parsers.ParserConfigurationException;
import javax.xml.transform.TransformerException;
import javax.xml.transform.TransformerFactory;
import javax.xml.transform.dom.DOMSource;
import javax.xml.transform.stream.StreamResult;
import org.w3c.dom.Document;
import org.w3c.dom.Element;
import org.w3c.dom.Node;
import org.xml.sax.SAXException;
import org.xml.sax.helpers.DefaultHandler;

/** Reads and writes the portable baseline carrier and verifies its native observation identities. */
final class PptxPackage {
    static final int MAX_FILE = 32 * 1024 * 1024;
    static final int MAX_EXPANDED = 128 * 1024 * 1024;
    private static final int MAX_PARTS = 4096;
    static final String P = "http://schemas.openxmlformats.org/presentationml/2006/main";
    static final String A = "http://schemas.openxmlformats.org/drawingml/2006/main";
    static final String R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships";
    static final String REL = "http://schemas.openxmlformats.org/package/2006/relationships";
    static final String TYPES = "http://schemas.openxmlformats.org/package/2006/content-types";
    static final String BASELINE = "urn:scjson:pptx:baseline:1";
    static final String DS = "http://schemas.openxmlformats.org/officeDocument/2006/customXml";
    private static final Set<String> VIEWS = Set.of("TABULAR", "BUBBLE");
    private static final Pattern ID = Pattern.compile("[A-Z0-9][A-Z0-9_./:-]*");
    private static final Pattern UUID = Pattern.compile("[0-9A-F]{8}-(?:[0-9A-F]{4}-){3}[0-9A-F]{12}");
    private static final ObjectMapper JSON = new ObjectMapper()
            .enable(JsonParser.Feature.STRICT_DUPLICATE_DETECTION)
            .enable(DeserializationFeature.FAIL_ON_TRAILING_TOKENS)
            .enable(DeserializationFeature.USE_BIG_DECIMAL_FOR_FLOATS);

    private PptxPackage() {}

    static IllegalArgumentException error(String code) {
        return new IllegalArgumentException(code);
    }

    static IllegalArgumentException error(String code, String detail) {
        return error(code + ": " + detail);
    }

    static byte[] read(Path path, int max) throws IOException {
        if (Files.size(path) > max) {
            throw error("package-size");
        }
        try (var input = Files.newInputStream(path)) {
            var bytes = input.readNBytes(max + 1);
            if (bytes.length > max) {
                throw error("package-size");
            }
            return bytes;
        }
    }

    static ObjectNode parse(byte[] data) {
        try {
            return requireObject(JSON.readTree(data), "JSON payload");
        } catch (IOException e) {
            throw error("invalid-baseline", e.getMessage());
        }
    }

    static byte[] bytes(JsonNode node) {
        try {
            return JSON.writeValueAsBytes(node);
        } catch (IOException e) {
            throw error("invalid-baseline", e.getMessage());
        }
    }

    static ObjectNode object(Object... values) {
        var result = JSON.createObjectNode();
        for (int i = 0; i < values.length; i += 2) {
            result.set((String) values[i], JSON.valueToTree(values[i + 1]));
        }
        return result;
    }

    static ArrayNode array(Object... values) {
        var result = JSON.createArrayNode();
        for (Object value : values) {
            result.add(JSON.<JsonNode>valueToTree(value));
        }
        return result;
    }

    static ObjectNode requireObject(JsonNode node, String label) {
        if (node instanceof ObjectNode result) {
            return result;
        }
        throw error("invalid-baseline", "Expected an object for " + label);
    }

    static ArrayNode requireArray(JsonNode node, String label) {
        if (node instanceof ArrayNode result) {
            return result;
        }
        throw error("invalid-baseline", "Expected an array for " + label);
    }

    static String string(JsonNode node, String label) {
        if (node != null && node.isTextual()) {
            return node.textValue();
        }
        throw error("invalid-baseline", "Expected text for " + label);
    }

    static List<String> strings(JsonNode node, String label) {
        List<String> result = new ArrayList<>();
        for (var value : requireArray(node, label)) {
            result.add(string(value, label));
        }
        return result;
    }

    static String base64(byte[] data) {
        return Base64.getEncoder().encodeToString(data);
    }

    static byte[] unbase64(String text) {
        byte[] data;
        try {
            data = Base64.getDecoder().decode(text);
        } catch (IllegalArgumentException ignored) {
            throw error("invalid-baseline", "Invalid base64 payload");
        }
        if (!base64(data).equals(text)) {
            throw error("invalid-baseline", "Expected canonical base64");
        }
        return data;
    }

    static String digest(byte[] data) {
        try {
            return HexFormat.of().withUpperCase().formatHex(MessageDigest.getInstance("SHA-256").digest(data));
        } catch (NoSuchAlgorithmException e) {
            throw new IllegalStateException(e);
        }
    }

    static Document document() {
        try {
            return DocumentBuilderFactory.newDefaultInstance().newDocumentBuilder().newDocument();
        } catch (ParserConfigurationException e) {
            throw new IllegalStateException(e);
        }
    }

    private static Element xml(byte[] data) {
        try {
            var factory = DocumentBuilderFactory.newDefaultInstance();
            factory.setNamespaceAware(true);
            factory.setXIncludeAware(false);
            factory.setExpandEntityReferences(false);
            factory.setFeature(XMLConstants.FEATURE_SECURE_PROCESSING, true);
            factory.setFeature("http://apache.org/xml/features/disallow-doctype-decl", true);
            factory.setAttribute(XMLConstants.ACCESS_EXTERNAL_DTD, "");
            factory.setAttribute(XMLConstants.ACCESS_EXTERNAL_SCHEMA, "");
            factory.setAttribute("jdk.xml.maxElementDepth", "256");
            var parser = factory.newDocumentBuilder();
            parser.setErrorHandler(new DefaultHandler());
            return parser.parse(new ByteArrayInputStream(data)).getDocumentElement();
        } catch (ParserConfigurationException | SAXException | IOException e) {
            throw error("invalid-package", e.getMessage());
        }
    }

    static boolean named(Element node, String ns, String name) {
        return node != null && name.equals(node.getLocalName()) && ns.equals(node.getNamespaceURI());
    }

    static Element parent(Element node) {
        return node != null && node.getParentNode() instanceof Element element ? element : null;
    }

    static Element child(Element node, String ns, String name) {
        if (node != null) {
            for (Node item = node.getFirstChild(); item != null; item = item.getNextSibling()) {
                if (item instanceof Element element && named(element, ns, name)) {
                    return element;
                }
            }
        }
        return null;
    }

    static List<Element> children(Element node, String ns, String name) {
        List<Element> result = new ArrayList<>();
        if (node != null) {
            for (Node item = node.getFirstChild(); item != null; item = item.getNextSibling()) {
                if (item instanceof Element element && named(element, ns, name)) {
                    result.add(element);
                }
            }
        }
        return result;
    }

    static List<Element> descendants(Element node, String ns, String name) {
        if (node == null) {
            return List.of();
        }
        var nodes = node.getElementsByTagNameNS(ns, name);
        List<Element> result = new ArrayList<>(nodes.getLength());
        for (int i = 0; i < nodes.getLength(); i++) {
            result.add((Element) nodes.item(i));
        }
        return result;
    }

    static String relPart(String part) {
        int i = part.lastIndexOf('/') + 1;
        return part.substring(0, i) + "_rels/" + part.substring(i) + ".rels";
    }

    private static final class Parts implements AutoCloseable {
        private final ZipFile zip;
        private final Map<String, ZipEntry> entries = new LinkedHashMap<>();

        Parts(Path path) throws IOException {
            if (Files.size(path) > MAX_FILE) {
                throw error("package-size");
            }
            zip = new ZipFile(path.toFile());
            try {
                if (zip.size() > MAX_PARTS) {
                    throw error("package-parts");
                }
                long total = 0;
                var names = new HashSet<String>();
                for (var entry : Collections.list(zip.entries())) {
                    var name = entry.getName();
                    if (!names.add(name.toLowerCase(Locale.ROOT)) || entry.getSize() < 0
                            || entry.getSize() > MAX_EXPANDED - total) {
                        throw error("package-parts");
                    }
                    entries.put(name, entry);
                    total += entry.getSize();
                }
            } catch (RuntimeException e) {
                zip.close();
                throw e;
            }
        }

        Element part(String name) throws IOException {
            var entry = entries.get(name);
            if (entry == null) {
                throw error("missing-part", name);
            }
            try (var input = zip.getInputStream(entry)) {
                var data = input.readNBytes(Math.toIntExact(entry.getSize()) + 1);
                if (data.length != entry.getSize()) {
                    throw error("invalid-package", name);
                }
                return xml(data);
            }
        }

        Map<String, Element> rels(String part) throws IOException {
            String path = relPart(part);
            Map<String, Element> result = new LinkedHashMap<>();
            if (entries.containsKey(path)) {
                Element root = part(path);
                if (!named(root, REL, "Relationships")) {
                    throw error("invalid-relationships", path);
                }
                for (var link : children(root, REL, "Relationship")) {
                    var id = link.getAttribute("Id");
                    if (id.isEmpty() || result.putIfAbsent(id, link) != null) {
                        throw error("invalid-relationships", path);
                    }
                }
            }
            return result;
        }

        String related(String owner, Map<String, Element> links, String id, String type) {
            Element link = links.get(id);
            if (link == null || !link.getAttribute("Type").equals(R + "/" + type)
                    || (link.hasAttribute("TargetMode") && !link.getAttribute("TargetMode").equals("Internal"))) {
                throw error("invalid-relationship", owner + " " + id);
            }
            var target = URI.create(link.getAttribute("Target"));
            if (target.isAbsolute() || target.getRawAuthority() != null
                    || target.getRawFragment() != null || target.getRawQuery() != null) {
                throw error("invalid-relationship-target", target.toString());
            }
            var path = target.getPath();
            if (path == null || path.isEmpty() || path.startsWith("//") || path.indexOf('\\') >= 0
                    || path.chars().anyMatch(ch -> ch < 32)) {
                throw error("invalid-relationship-target", target.toString());
            }
            if (!path.startsWith("/")) {
                path = owner.substring(0, owner.lastIndexOf('/') + 1) + path;
            }
            var segments = new ArrayList<String>();
            for (String segment : path.split("/")) {
                if (segment.equals("..")) {
                    if (segments.isEmpty()) {
                        throw error("invalid-relationship-target", target.toString());
                    }
                    segments.remove(segments.size() - 1);
                } else if (!segment.isEmpty() && !segment.equals(".")) {
                    segments.add(segment);
                }
            }
            var resolved = String.join("/", segments);
            if (!entries.containsKey(resolved)) {
                throw error("missing-part", resolved);
            }
            return resolved;
        }

        @Override
        public void close() throws IOException {
            zip.close();
        }
    }

    static final class Baseline {
        final byte[] payload;
        final String hash;
        final String instance;
        final String scope;
        final ObjectNode manifest;
        final ObjectNode objects;
        final ObjectNode pairs;
        final List<String> views;
        final List<String> roots;
        final Set<String> available = new HashSet<>();
        final Map<String, byte[]> charts = new LinkedHashMap<>();

        Baseline(byte[] payload) {
            this.payload = payload;
            hash = digest(payload);
            manifest = parse(payload);
            if (!manifest.path("version").isIntegralNumber() || !manifest.path("version").asText().equals("1")) {
                throw error("unsupported-manifest-version");
            }
            instance = string(manifest.get("instance"), "instance");
            scope = string(manifest.get("scope"), "scope");
            views = strings(manifest.get("views"), "view");
            if (!UUID.matcher(instance).matches() || !Set.of("complete", "selected").contains(scope)
                    || views.isEmpty() || !VIEWS.containsAll(views) || new HashSet<>(views).size() != views.size()) {
                throw error("invalid-baseline", "Invalid instance, scope, or views");
            }
            for (var chart : requireArray(manifest.get("charts"), "charts")) {
                var key = string(chart.get("id"), "chart ID");
                if (!"base64".equals(chart.path("encoding").asText())) {
                    throw error("unsupported-baseline-encoding");
                }
                var data = unbase64(string(chart.get("scjson"), "chart payload"));
                if (!digest(data).equals(chart.path("digest").asText())) {
                    throw error("chart-digest-mismatch", key);
                }
                if (key.isEmpty() || charts.putIfAbsent(key, data) != null) {
                    throw error("invalid-baseline", "Invalid or duplicate chart ID");
                }
                parse(data);
            }
            roots = strings(manifest.get("roots"), "root");
            if (roots.isEmpty() || !charts.keySet().containsAll(roots) || roots.size() != new HashSet<>(roots).size()) {
                throw error("invalid-baseline", "Invalid roots");
            }
            requireObject(manifest.get("positions"), "positions");
            objects = requireObject(manifest.get("objects"), "objects");
            pairs = requireObject(manifest.get("pairs"), "pairs");
            var omitted = strings(manifest.path("omitted").isMissingNode() ? array() : manifest.get("omitted"), "omitted");
            objects.fieldNames().forEachRemaining(available::add);
            if (available.isEmpty() || !available.containsAll(omitted) || omitted.size() != new HashSet<>(omitted).size()
                    || (!omitted.isEmpty() && !scope.equals("selected"))) {
                throw error("invalid-baseline", "Invalid object inventory");
            }
            available.removeAll(omitted);
            objects.fields().forEachRemaining(entry -> validateObject(entry.getKey(), entry.getValue()));
            pairs.fields().forEachRemaining(entry -> validatePair(entry.getKey(), entry.getValue()));
        }

        private void validateObject(String key, JsonNode item) {
            if (!ID.matcher(key).matches() || !charts.containsKey(item.path("chart").asText())
                    || !item.path("host").isObject() || item.path("host").isEmpty()
                    || !views.contains(item.path("view").asText())
                    || !ID.matcher(item.path("sheet").asText()).matches()
                    || !ID.matcher(item.path("role").asText()).matches()) {
                throw error("invalid-baseline", "Invalid object " + key);
            }
            if (item.has("pair") && !strings(pairs.get(item.path("pair").asText()), "pair").contains(key)) {
                throw error("invalid-baseline", "Undeclared pair on " + key);
            }
        }

        private void validatePair(String key, JsonNode item) {
            var members = strings(item, "pair");
            if (!ID.matcher(key).matches() || members.size() != 2 || members.get(0).equals(members.get(1))) {
                throw error("invalid-baseline", "Invalid pair " + key);
            }
            var left = requireObject(objects.get(members.get(0)), "left member");
            var right = requireObject(objects.get(members.get(1)), "right member");
            var roles = new HashSet<>(List.of(left.path("role").asText(), right.path("role").asText()));
            if (!left.path("chart").equals(right.path("chart")) || !left.path("view").equals(right.path("view"))
                    || left.path("sheet").equals(right.path("sheet")) || !roles.equals(Set.of("INPUT", "OUTPUT"))
                    || !key.equals(left.path("pair").asText()) || !key.equals(right.path("pair").asText())) {
                throw error("invalid-baseline", "Inconsistent pair " + key);
            }
        }

        Map<String, String> tags(String key) {
            JsonNode item = objects.get(key);
            if (item == null) {
                throw error("unknown-object", key);
            }
            Map<String, String> result = new LinkedHashMap<>();
            result.put("SCJSON_INSTANCE", instance);
            result.put("SCJSON_BASELINE", hash);
            result.put("SCJSON_OBJECT", key);
            for (var field : List.of("view", "sheet", "role", "pair")) {
                if (item.has(field)) {
                    result.put("SCJSON_" + field.toUpperCase(Locale.ROOT), string(item.get(field), field));
                }
            }
            return result;
        }
    }

    record Binding(String slide, Element shape, JsonNode descriptor) {}
    record Inspection(Baseline baseline, boolean attached, String scope, Map<String, Binding> bindings) {}
    private record SheetIdentity(String chart, String view, String sheet) {}

    static Inspection inspect(Path path, Baseline supplied, List<String> selected) throws IOException {
        try (var parts = new Parts(path)) {
            var rootLinks = parts.rels("");
            var roots = rootLinks.entrySet().stream()
                    .filter(link -> (R + "/officeDocument").equals(link.getValue().getAttribute("Type")))
                    .map(Map.Entry::getKey).toList();
            if (roots.size() != 1) {
                throw error("missing-presentation");
            }
            String presentation = parts.related("", rootLinks, roots.get(0), "officeDocument");
            Element root = parts.part(presentation);
            if (!named(root, P, "presentation")) {
                throw error("missing-presentation", presentation);
            }
            var links = parts.rels(presentation);
            Baseline attached = attached(parts, presentation, root, links);
            if (attached != null && supplied != null && !Arrays.equals(attached.payload, supplied.payload)) {
                throw error("baseline-digest-mismatch");
            }
            if (attached == null && (supplied == null || selected.isEmpty())) {
                throw error("matching-baseline-required");
            }
            Baseline baseline = attached == null ? supplied : attached;
            Map<String, Binding> bindings = bind(parts, presentation, root, links, baseline);
            Set<String> requested = selected.isEmpty() ? baseline.available : new HashSet<>(selected);
            if ((!selected.isEmpty() && requested.size() != selected.size())
                    || !baseline.available.containsAll(requested) || !requested.equals(bindings.keySet())) {
                throw error("requested-scope-mismatch");
            }
            return new Inspection(baseline, attached != null, selected.isEmpty() ? baseline.scope : "selected", bindings);
        }
    }

    private static Baseline attached(Parts parts, String part, Element root, Map<String, Element> links)
            throws IOException {
        Baseline attached = null;
        for (var item : children(child(root, P, "custDataLst"), P, "custData")) {
            var body = parts.part(parts.related(part, links, item.getAttributeNS(R, "id"), "customXml"));
            if (!named(body, BASELINE, "baseline")) {
                continue;
            }
            if (attached != null) {
                throw error("multiple-baselines");
            }
            if (!body.getAttribute("version").equals("1") || !body.getAttribute("encoding").equals("base64")
                    || body.getElementsByTagName("*").getLength() != 0) {
                throw error("unsupported-baseline-version");
            }
            var data = unbase64(body.getTextContent());
            if (!digest(data).equals(body.getAttribute("sha256"))) {
                throw error("baseline-digest-mismatch");
            }
            attached = new Baseline(data);
        }
        return attached;
    }

    private static Map<String, Binding> bind(Parts parts, String part, Element root,
            Map<String, Element> links, Baseline baseline) throws IOException {
        Map<String, Binding> bindings = new LinkedHashMap<>();
        Map<SheetIdentity, String> sheets = new LinkedHashMap<>();
        for (var slideRef : children(child(root, P, "sldIdLst"), P, "sldId")) {
            var slidePart = parts.related(part, links, slideRef.getAttributeNS(R, "id"), "slide");
            var slide = parts.part(slidePart);
            var slideLinks = parts.rels(slidePart);
            Map<String, Integer> shapeIds = new LinkedHashMap<>();
            for (var props : descendants(slide, P, "cNvPr")) {
                shapeIds.merge(props.getAttribute("id"), 1, Integer::sum);
            }
            for (var props : descendants(slide, P, "nvPr")) {
                var tagRef = child(child(props, P, "custDataLst"), P, "tags");
                if (tagRef == null) {
                    continue;
                }
                var tagPart = parts.related(slidePart, slideLinks, tagRef.getAttributeNS(R, "id"), "tags");
                var tagList = parts.part(tagPart);
                Map<String, String> tags = new LinkedHashMap<>();
                Set<String> names = new HashSet<>();
                boolean duplicate = false;
                for (var entry : children(tagList, P, "tag")) {
                    var name = entry.getAttribute("name");
                    duplicate |= !names.add(name);
                    if (name.startsWith("SCJSON_")) {
                        tags.put(name, entry.getAttribute("val"));
                    }
                }
                if (tags.isEmpty()) {
                    continue;
                }
                String key = tags.getOrDefault("SCJSON_OBJECT", "");
                if (!baseline.instance.equals(tags.get("SCJSON_INSTANCE"))) {
                    throw error("export-instance-mismatch", key);
                }
                if (!baseline.hash.equals(tags.get("SCJSON_BASELINE"))) {
                    throw error("baseline-digest-mismatch", key);
                }
                if (duplicate || !baseline.tags(key).equals(tags)) {
                    throw error("object-identity-mismatch", key);
                }
                var wrapper = parent(props);
                var shape = parent(wrapper);
                var nativeProps = child(wrapper, P, "cNvPr");
                var nativeId = nativeProps == null ? "" : nativeProps.getAttribute("id");
                if (shape == null || nativeId.isEmpty()) {
                    throw error("missing-shape-id", key);
                }
                var item = baseline.objects.get(key);
                var identity = new SheetIdentity(item.path("chart").asText(), item.path("view").asText(),
                        item.path("sheet").asText());
                var previousSlide = sheets.putIfAbsent(identity, slidePart);
                if (shapeIds.getOrDefault(nativeId, 0) != 1
                        || bindings.putIfAbsent(key, new Binding(slidePart, shape, item)) != null) {
                    throw error("duplicate-object", key);
                }
                if (previousSlide != null && !previousSlide.equals(slidePart)) {
                    throw error("split-sheet", identity.sheet());
                }
            }
        }
        return bindings;
    }

    static byte[] build(Map<String, Element> parts) throws IOException {
        if (parts.size() > MAX_PARTS) {
            throw error("package-parts");
        }
        var buffer = new ByteArrayOutputStream();
        try (var zip = new ZipOutputStream(buffer)) {
            long expanded = 0;
            var factory = TransformerFactory.newDefaultInstance();
            factory.setAttribute(XMLConstants.ACCESS_EXTERNAL_DTD, "");
            factory.setAttribute(XMLConstants.ACCESS_EXTERNAL_STYLESHEET, "");
            var transformer = factory.newTransformer();
            for (var part : parts.entrySet()) {
                var xml = new ByteArrayOutputStream();
                transformer.transform(new DOMSource(part.getValue()), new StreamResult(xml));
                expanded += xml.size();
                if (expanded > MAX_EXPANDED) {
                    throw error("package-parts");
                }
                zip.putNextEntry(new ZipEntry(part.getKey()));
                xml.writeTo(zip);
                zip.closeEntry();
            }
        } catch (TransformerException e) {
            throw new IOException("Unable to serialize PowerPoint XML", e);
        }
        if (buffer.size() > MAX_FILE) {
            throw error("package-size");
        }
        return buffer.toByteArray();
    }
}
