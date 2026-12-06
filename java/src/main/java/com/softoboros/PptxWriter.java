/*
 * Agent Name: java-pptx-writer
 *
 * Part of the scjson project.
 * Developed by Softoboros Technology Inc.
 * Licensed under the BSD 1-Clause License.
 */
package com.softobros;

import java.io.IOException;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.UUID;
import javax.xml.XMLConstants;
import org.w3c.dom.Element;
import org.w3c.dom.Node;

import static com.softobros.PptxPackage.*;
import static com.softobros.PptxScene.*;

/** Emits editable PresentationML and links each native object to its verified baseline record. */
final class PptxWriter {
    static final int EMU_PER_PX = 9525;
    private static final String OFFICE = "application/vnd.openxmlformats-officedocument.";
    private static final String PRESENTATION = "ppt/presentation.xml";
    private static final String MASTER = "ppt/slideMasters/slideMaster1.xml";
    private static final String LAYOUT = "ppt/slideLayouts/slideLayout1.xml";
    private static final String THEME = "ppt/theme/theme1.xml";
    private static final String CARRIER = "customXml/item1.xml";
    private static final String CARRIER_PROPS = "customXml/itemProps1.xml";
    private static final String[] COLORS = {"dk1", "lt1", "dk2", "lt2", "accent1", "accent2",
        "accent3", "accent4", "accent5", "accent6", "hlink", "folHlink"};

    record Export(byte[] deck, byte[] baseline, List<String> diagnostics) {}
    private record Attribute(String name, Object value) {}
    private record Fit(double scale, double x, double y) {
        Box position(Box value) {
            return new Box(50 + (value.x() - x) * scale, 80 + (value.y() - y) * scale,
                    value.width() * scale, value.height() * scale);
        }
    }

    private final org.w3c.dom.Document document = document();
    private final Map<String, Element> parts = new LinkedHashMap<>();
    private final Element types = c("Types",
            c("Default", attr("Extension", "rels"), attr("ContentType", "application/vnd.openxmlformats-package.relationships+xml")),
            c("Default", attr("Extension", "xml"), attr("ContentType", "application/xml")));

    static Export write(byte[] payload, String view) throws IOException {
        return new PptxWriter().render(payload, new PptxScene(parse(payload), view));
    }

    private Export render(byte[] payload, PptxScene scene) throws IOException {
        parts.put("[Content_Types].xml", types);
        var objects = object();
        var observations = object();
        for (Sheet sheet : scene.sheets) {
            sheet.marks.add(0, new Mark("FRAME-" + sheet.key, "FRAME", object("frame", sheet.key),
                    object("kind", "frame", "dimensions", array(FRAME_WIDTH, FRAME_HEIGHT)),
                    new Box(0, 0, FRAME_WIDTH, FRAME_HEIGHT), "frame", ""));
            for (Mark mark : sheet.marks) {
                var item = object("chart", CHART, "view", sheet.view, "sheet", sheet.key,
                        "role", mark.role(), "host", mark.host());
                if (mark.pair() != null) {
                    item.put("pair", mark.pair());
                }
                objects.set(mark.key(), item);
                if (!mark.observation().isEmpty()) {
                    observations.set(mark.key(), mark.observation());
                }
            }
        }
        var baseline = new Baseline(bytes(object("version", 1, "instance", uuid(), "scope", "complete",
                "views", scene.views, "roots", array(CHART), "charts",
                array(object("id", CHART, "encoding", "base64", "digest", digest(payload), "scjson", base64(payload))),
                "positions", object("observations", observations), "objects", objects, "pairs", scene.pairs)));

        var slides = p("sldIdLst");
        var presRels = relationships(link("rId1", "slideMaster", "slideMasters/slideMaster1.xml"),
                link("rId2", "customXml", "../" + CARRIER));
        Map<Sheet, Integer> numbers = new LinkedHashMap<>();
        for (Sheet sheet : scene.sheets) {
            numbers.put(sheet, numbers.size() + 1);
        }
        for (var entry : numbers.entrySet()) {
            int slide = entry.getValue();
            String relationship = "rId" + (slide + 2);
            slides.appendChild(p("sldId", attr("id", slide + 255), attr("r:id", relationship)));
            presRels.appendChild(link(relationship, "slide", "slides/slide" + slide + ".xml"));
            slide(entry.getKey(), slide, numbers, baseline);
        }
        addPresentation(PRESENTATION, "presentation.main+xml", root(p("presentation",
                p("sldMasterIdLst", p("sldMasterId", attr("id", "2147483648"), attr("r:id", "rId1"))),
                slides, p("sldSz", attr("cx", emu(1280)), attr("cy", emu(720))),
                p("notesSz", attr("cx", emu(720)), attr("cy", emu(960))),
                p("custDataLst", p("custData", attr("r:id", "rId2"))))));
        parts.put(relPart(PRESENTATION), presRels);
        parts.put(relPart(""), relationships(link("rId1", "officeDocument", PRESENTATION)));

        add(CARRIER, "application/xml", element(BASELINE, "baseline", attr("version", 1), attr("encoding", "base64"),
                attr("sha256", baseline.hash), base64(baseline.payload)));
        var properties = element(DS, "ds:datastoreItem", element(DS, "ds:schemaRefs"));
        properties.setAttributeNS(DS, "ds:itemID", "{" + uuid() + "}");
        add(CARRIER_PROPS, OFFICE + "customXmlProperties+xml", properties);
        parts.put(relPart(CARRIER), relationships(link("rId1", "customXmlProps", "itemProps1.xml")));
        addPresentation(MASTER, "slideMaster+xml", master());
        addPresentation(LAYOUT, "slideLayout+xml", root(p("sldLayout", attr("type", "blank"), attr("preserve", 1),
                p("cSld", attr("name", "Blank"), tree()), colorOverride())));
        add(THEME, OFFICE + "theme+xml", theme());
        parts.put(relPart(MASTER), relationships(link("rId1", "slideLayout", "../slideLayouts/slideLayout1.xml"),
                link("rId2", "theme", "../theme/theme1.xml")));
        parts.put(relPart(LAYOUT), relationships(link("rId1", "slideMaster", "../slideMasters/slideMaster1.xml")));
        return new Export(build(parts), baseline.payload, scene.diagnostics);
    }

    private void slide(Sheet sheet, int number, Map<Sheet, Integer> numbers, Baseline baseline) {
        String part = "ppt/slides/slide" + number + ".xml";
        var links = relationships(link("rId1", "slideLayout", "../slideLayouts/slideLayout1.xml"));
        var tree = tree();
        var bounds = new Box(50, 24, 1170, 42);
        tree.appendChild(shape(2, new Mark("Title", "", object(), object(), bounds, "title", sheet.title),
                bounds, null, null, 1));
        var fit = fit(sheet);
        int relation = 1;
        int index = 0;
        for (Mark mark : sheet.marks) {
            String tagFile = "slide" + number + "-object" + (++index) + ".xml";
            String tagId = "rId" + (++relation);
            var tagList = p("tagLst");
            baseline.tags(mark.key()).forEach((name, value) ->
                    tagList.appendChild(p("tag", attr("name", name), attr("val", value))));
            addPresentation("ppt/tags/" + tagFile, "tags+xml", root(tagList));
            links.appendChild(link(tagId, "tags", "../tags/" + tagFile));
            String hyperlink = null;
            if (mark.peer() != null) {
                hyperlink = "rId" + (++relation);
                links.appendChild(link(hyperlink, "slide", "slide" + numbers.get(mark.peer()) + ".xml"));
            }
            var shape = mark.style().equals("table") ? grid(index + 2, mark, fit, tagId)
                    : shape(index + 2, mark, fit.position(mark.box()), tagId, hyperlink, fit.scale());
            tree.appendChild(shape);
        }
        addPresentation(part, "slide+xml", root(p("sld", p("cSld", attr("name", sheet.key), tree), colorOverride())));
        parts.put(relPart(part), links);
    }

    private static Fit fit(Sheet sheet) {
        double minX = 0, minY = 0, maxX = FRAME_WIDTH, maxY = FRAME_HEIGHT;
        for (Mark mark : sheet.marks) {
            Box box = mark.box();
            minX = Math.min(minX, box.x());
            minY = Math.min(minY, box.y());
            maxX = Math.max(maxX, box.x() + box.width());
            maxY = Math.max(maxY, box.y() + box.height());
        }
        return new Fit(Math.min(1, Math.min(1180 / (maxX - minX), 620 / (maxY - minY))), minX, minY);
    }

    private void addPresentation(String part, String mime, Element xml) {
        add(part, OFFICE + "presentationml." + mime, xml);
    }

    private void add(String part, String mime, Element xml) {
        parts.put(part, xml);
        types.appendChild(c("Override", attr("PartName", "/" + part), attr("ContentType", mime)));
    }

    private Element element(String ns, String name, Object... content) {
        final Element element = document.createElementNS(ns, name);
        for (Object item : content) {
            if (item instanceof Attribute attribute) {
                if (attribute.name().startsWith("r:")) {
                    element.setAttributeNS(R, attribute.name(), attribute.value().toString());
                } else {
                    element.setAttribute(attribute.name(), attribute.value().toString());
                }
            } else if (item instanceof Node child) {
                element.appendChild(child);
            } else if (item instanceof String text) {
                element.appendChild(document.createTextNode(text));
            } else {
                throw new IllegalArgumentException("Invalid XML child of " + name);
            }
        }
        return element;
    }

    private Element root(Element element) {
        element.setAttributeNS(XMLConstants.XMLNS_ATTRIBUTE_NS_URI, "xmlns:p", P);
        element.setAttributeNS(XMLConstants.XMLNS_ATTRIBUTE_NS_URI, "xmlns:a", A);
        element.setAttributeNS(XMLConstants.XMLNS_ATTRIBUTE_NS_URI, "xmlns:r", R);
        return element;
    }

    private Element p(String name, Object... children) {
        return element(P, "p:" + name, children);
    }

    private Element a(String name, Object... children) {
        return element(A, "a:" + name, children);
    }

    private Element c(String name, Object... children) {
        return element(TYPES, name, children);
    }

    private Element relationships(Element... links) {
        return element(REL, "Relationships", (Object[]) links);
    }

    private Element link(String id, String type, String target) {
        return element(REL, "Relationship", attr("Id", id), attr("Type", R + "/" + type), attr("Target", target));
    }

    private static Attribute attr(String name, Object value) {
        return new Attribute(name, value);
    }

    private static String uuid() {
        return UUID.randomUUID().toString().toUpperCase(Locale.ROOT);
    }

    private static long emu(double pixels) {
        return Math.round(pixels * EMU_PER_PX);
    }

    private Element offset(String name, Box bounds) {
        return a(name, attr("x", emu(bounds.x())), attr("y", emu(bounds.y())));
    }

    private Element extent(String name, Box bounds) {
        return a(name, attr("cx", emu(bounds.width())), attr("cy", emu(bounds.height())));
    }

    private Element transform(String namespace, Box bounds, double rotation) {
        var transform = element(namespace, (namespace.equals(P) ? "p" : "a") + ":xfrm",
                offset("off", bounds), extent("ext", bounds));
        if (rotation != 0) {
            transform.setAttribute("rot", Long.toString(Math.round(rotation * 60000)));
        }
        return transform;
    }

    private Element tree() {
        var bounds = new Box(0, 0, 0, 0);
        return p("spTree", p("nvGrpSpPr", p("cNvPr", attr("id", 1), attr("name", "")),
                p("cNvGrpSpPr"), p("nvPr")),
                p("grpSpPr", a("xfrm", offset("off", bounds), extent("ext", bounds),
                        offset("chOff", bounds), extent("chExt", bounds))));
    }

    private Element nativeProps(String kind, int id, String name, String tag, String href, boolean textBox) {
        var item = p("cNvPr", attr("id", id), attr("name", name));
        if (href != null) {
            item.appendChild(a("hlinkClick", attr("r:id", href), attr("action", "ppaction://hlinksldjump")));
        }
        var config = p("cNv" + kind + "Pr");
        if (textBox) {
            config.setAttribute("txBox", "1");
        }
        var properties = p("nvPr");
        if (tag != null) {
            properties.appendChild(p("custDataLst", p("tags", attr("r:id", tag))));
        }
        return p("nv" + kind + "Pr", item, config, properties);
    }

    private Element fill(String color) {
        return a("solidFill", a("srgbClr", attr("val", color)));
    }

    private Element body(boolean table, String text, double size, boolean bold) {
        var face = a("rPr", attr("sz", Math.round(Math.max(600, size * 100))), attr("b", bold ? 1 : 0),
                fill("172F48"), a("latin", attr("typeface", "Aptos")));
        var body = a("bodyPr", attr("anchor", "ctr"), attr("wrap", "square"), attr("lIns", emu(3)),
                attr("rIns", emu(2)), attr("tIns", emu(2)), attr("bIns", emu(2)), a("noAutofit"));
        var paragraph = a("p", a("r", face, a("t", text)));
        return table ? a("txBody", body, a("lstStyle"), paragraph) : p("txBody", body, a("lstStyle"), paragraph);
    }

    private Element shape(int id, Mark mark, Box display, String tag, String link, double scale) {
        var style = mark.style();
        var color = switch (style) {
            case "tag" -> "CFECE8";
            case "state" -> "DCEAFF";
            case "parallel" -> "E1DDF9";
            case "final" -> "BCECD9";
            case "history" -> "FFF1C4";
            default -> null;
        };
        var preset = switch (style) {
            case "tag" -> "homePlate";
            case "state", "parallel" -> "roundRect";
            case "final", "history" -> "ellipse";
            default -> "rect";
        };
        double rotation = mark.observation().path("values").path("rotation").asDouble(0);
        boolean route = style.equals("route");
        Element ink = route ? fill("486980") : color == null ? a("noFill") : fill("37586F");
        var line = a("ln", attr("w", 15875), ink);
        if (route) {
            line.appendChild(a("tailEnd", attr("type", "triangle")));
        }
        var result = p("sp", nativeProps("Sp", id, mark.key(), tag, link, style.equals("title") || style.equals("text")),
                p("spPr", transform(A, display, rotation),
                        route ? freeform(mark) : a("prstGeom", attr("prst", preset), a("avLst")),
                        color == null ? a("noFill") : fill(color), line));
        if (!route && !style.equals("frame")) {
            double size = style.equals("title") ? 25 : color == null ? 11 : 14;
            result.appendChild(body(false, mark.title(), size * scale,
                    style.equals("title") || (color != null && !style.equals("tag"))));
        }
        return result;
    }

    private Element freeform(Mark mark) {
        Box box = mark.box();
        var path = a("path", attr("w", emu(box.width())), attr("h", emu(box.height())), attr("fill", "none"));
        for (Command command : mark.commands()) {
            var part = a(command.operation());
            for (RoutePoint pt : command.points()) {
                part.appendChild(a("pt", attr("x", emu(pt.point().x() - box.x())),
                        attr("y", emu(pt.point().y() - box.y()))));
            }
            path.appendChild(part);
        }
        return a("custGeom", a("pathLst", path));
    }

    private Element grid(int id, Mark mark, Fit fit, String tag) {
        var layout = mark.observation().path("values");
        var columns = a("tblGrid");
        for (var width : layout.path("column_widths")) {
            columns.appendChild(a("gridCol", attr("w", emu(number(width) * fit.scale()))));
        }
        var table = a("tbl", a("tblPr", attr("firstRow", 0)), columns);
        int index = 0;
        for (var item : layout.path("row_order")) {
            String key = item.asText();
            double height = number(layout.path("row_heights").path(key));
            var row = a("tr", attr("h", emu(height * fit.scale())));
            List<String> cells = mark.rows().get(key);
            for (int col = 0; col < cells.size(); col++) {
                String background = col == 0 ? "E6F1FB" : index % 2 == 0 ? "FFFFFF" : "F0F6FA";
                row.appendChild(a("tc", body(true, cells.get(col), 11 * fit.scale(), col == 0),
                        a("tcPr", attr("marL", emu(5 * fit.scale())), attr("marR", emu(4 * fit.scale())),
                                attr("marT", emu(2 * fit.scale())), attr("marB", emu(2 * fit.scale())), fill(background))));
            }
            table.appendChild(row);
            index++;
        }
        return p("graphicFrame", nativeProps("GraphicFrame", id, mark.key(), tag, null, false),
                transform(P, fit.position(mark.box()), 0), a("graphic",
                        a("graphicData", attr("uri", "http://schemas.openxmlformats.org/drawingml/2006/table"), table)));
    }

    private Element colorOverride() {
        return p("clrMapOvr", a("masterClrMapping"));
    }

    private Element master() {
        var map = p("clrMap", attr("bg1", "lt1"), attr("tx1", "dk1"), attr("bg2", "lt2"), attr("tx2", "dk2"));
        for (int i = 4; i < COLORS.length; i++) {
            map.setAttribute(COLORS[i], COLORS[i]);
        }
        return root(p("sldMaster", p("cSld", tree()), map,
                p("sldLayoutIdLst", p("sldLayoutId", attr("id", "2147483649"), attr("r:id", "rId1"))),
                p("txStyles", p("titleStyle"), p("bodyStyle"), p("otherStyle"))));
    }

    private Element font(String name) {
        return a(name, a("latin", attr("typeface", "Aptos")), a("ea", attr("typeface", "")),
                a("cs", attr("typeface", "")));
    }

    private Element theme() {
        String[] values = {"000000", "FFFFFF", "172F48", "F0F6FA", "37586F", "486980", "66A8A2", "5A79A8",
            "9669AB", "A37838", "0B65B0", "675481"};
        var colors = a("clrScheme", attr("name", "scjson"));
        for (int i = 0; i < COLORS.length; i++) {
            colors.appendChild(a(COLORS[i], a("srgbClr", attr("val", values[i]))));
        }
        var fill = a("fillStyleLst");
        var line = a("lnStyleLst");
        var effect = a("effectStyleLst");
        var background = a("bgFillStyleLst");
        for (int i = 1; i <= 3; i++) {
            fill.appendChild(fill("FFFFFF"));
            line.appendChild(a("ln", attr("w", i * EMU_PER_PX), fill("37586F")));
            effect.appendChild(a("effectStyle", a("effectLst")));
            background.appendChild(fill("FFFFFF"));
        }
        return root(a("theme", attr("name", "scjson"), a("themeElements", colors,
                a("fontScheme", attr("name", "Aptos"), font("majorFont"), font("minorFont")),
                a("fmtScheme", attr("name", "scjson"), fill, line, effect, background))));
    }
}
