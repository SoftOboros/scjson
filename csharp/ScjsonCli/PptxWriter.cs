/*
Agent Name: cs-pptx-writer

Part of the scjson project.
Developed by Softoboros Technology Inc.
Licensed under the BSD 1-Clause License.
*/

using System.Xml.Linq;
using Newtonsoft.Json.Linq;
using static ScjsonCli.PptxPackage;
using static ScjsonCli.PptxScene;

namespace ScjsonCli;

/// <summary>Writes editable PresentationML objects, their relationships and the scjson package carrier.</summary>
internal static class PptxWriter
{
    internal const int EmuPerPixel = 9525;
    private const string Format = "application/vnd.openxmlformats-officedocument.presentationml.";
    private const string DrawingFormat = "application/vnd.openxmlformats-officedocument.";
    private const string SlideMaster = "ppt/slideMasters/slideMaster1.xml";
    private const string SlideLayout = "ppt/slideLayouts/slideLayout1.xml";
    private const string Theme = "ppt/theme/theme1.xml";
    private const string Carrier = "customXml/item1.xml";
    private const string CarrierProps = "customXml/itemProps1.xml";
    private const string Presentation = "ppt/presentation.xml";

    internal sealed record Export(byte[] Data, byte[] Baseline, IReadOnlyList<string> Diagnostics);
    private sealed record Geometry(double Scale, double X, double Y)
    {
        internal Rect Box(Rect rectangle) => new(
            50+(rectangle.X-X)*Scale, 80+(rectangle.Y-Y)*Scale, rectangle.Width*Scale, rectangle.Height*Scale);
    }

    internal static Export Write(byte[] payload, string view)
    {
        var chart = Parse(payload);
        var scene = new PptxScene(chart, view);
        var objects = new JObject();
        var observations = new JObject();
        var marksBySheet = new Dictionary<Sheet, Mark[]>();
        foreach (var sheet in scene.Sheets)
        {
            var frame = new Mark($"FRAME-{sheet.Key}", "FRAME", new JObject { ["frame"] = sheet.Key },
                new JObject { ["kind"] = "frame", ["dimensions"] = new JArray(FrameWidth, FrameHeight) },
                new Rect(0, 0, FrameWidth, FrameHeight), "frame");
            Mark[] marks = [frame, .. sheet.Marks];
            marksBySheet.Add(sheet, marks);
            foreach (var mark in marks)
            {
                var item = new JObject { ["chart"] = ChartId, ["view"] = sheet.View, ["sheet"] = sheet.Key,
                    ["role"] = mark.Role, ["host"] = mark.Host };
                if (mark.Pair is not null)
                    item["pair"] = mark.Pair;
                objects.Add(mark.Key, item);
                if (mark.Observation.Count > 0)
                    observations.Add(mark.Key, mark.Observation);
            }
        }
        var instance = Guid.NewGuid().ToString("D").ToUpperInvariant();
        var manifest = new JObject
        {
            ["version"] = 1, ["instance"] = instance, ["scope"] = "complete", ["views"] = new JArray(scene.Views),
            ["roots"] = new JArray(ChartId), ["charts"] = new JArray(new JObject
            {
                ["id"] = ChartId, ["encoding"] = "base64", ["scjson"] = Convert.ToBase64String(payload),
                ["digest"] = Digest(payload)
            }),
            ["positions"] = new JObject { ["observations"] = observations }, ["objects"] = objects, ["pairs"] = scene.Pairs
        };
        var baseline = new Baseline(JsonBytes(manifest));

        var parts = new Dictionary<string, XElement>();
        var types = new XElement(Types + "Types",
            new XElement(Types + "Default", new XAttribute("Extension", "rels"),
                new XAttribute("ContentType", "application/vnd.openxmlformats-package.relationships+xml")),
            new XElement(Types + "Default", new XAttribute("Extension", "xml"), new XAttribute("ContentType", "application/xml")));
        parts.Add("[Content_Types].xml", types);

        void Add(string path, string contentType, XElement node)
        {
            parts.Add(path, node);
            types.Add(new XElement(Types + "Override", new XAttribute("PartName", "/"+path),
                new XAttribute("ContentType", contentType)));
        }
        void Relate(string source, params XElement[] links) =>
            parts.Add(RelationshipPart(source), new XElement(Rel + "Relationships", links));

        var ids = scene.Sheets.Select((sheet, index) => (sheet, number: index+1)).ToDictionary(x => x.sheet, x => x.number);
        var slideRefs = new XElement(P + "sldIdLst");
        var presentationRels = Relationships();
        presentationRels.Add(Relationship("rId1", "slideMaster", "slideMasters/slideMaster1.xml"),
            Relationship("rId2", "customXml", "../"+Carrier));
        foreach (var (sheet, number) in ids)
        {
            var link = "rId"+(number+2);
            slideRefs.Add(new XElement(P + "sldId", new XAttribute("id", number+255), new XAttribute(R + "id", link)));
            presentationRels.Add(Relationship(link, "slide", $"slides/slide{number}.xml"));
            var slidePath = $"ppt/slides/slide{number}.xml";
            var sheetRels = Relationships();
            sheetRels.Add(Relationship("rId1", "slideLayout", "../slideLayouts/slideLayout1.xml"));
            var tree = Tree();
            var marks = marksBySheet[sheet];
            var minX = Math.Min(0, marks.Min(mark => mark.Bounds.X));
            var minY = Math.Min(0, marks.Min(mark => mark.Bounds.Y));
            var maxX = Math.Max(FrameWidth, marks.Max(mark => mark.Bounds.X+mark.Bounds.Width));
            var maxY = Math.Max(FrameHeight, marks.Max(mark => mark.Bounds.Y+mark.Bounds.Height));
            var geometry = new Geometry(Math.Min(1, Math.Min(1180/(maxX-minX), 620/(maxY-minY))), minX, minY);
            tree.Add(Shape(2, new Mark("Title", "", new JObject(), new JObject(), new Rect(50,24,1170,42),
                "title", sheet.Title), new Rect(50,24,1170,42), null, null, 1));
            var relationId = 1;
            var tagIndex = 0;
            for (var i = 0; i < marks.Length; i++)
            {
                var mark = marks[i];
                var tagName = $"slide{number}-object{++tagIndex}.xml";
                var tagRel = "rId"+(++relationId);
                sheetRels.Add(Relationship(tagRel, "tags", "../tags/"+tagName));
                Add("ppt/tags/"+tagName, Format+"tags+xml", Root(P+"tagLst",
                    baseline.Tags(mark.Key).Select(pair => new XElement(P+"tag", new XAttribute("name", pair.Key),
                        new XAttribute("val", pair.Value)))));
                string? href = null;
                if (mark.Link is Sheet destination)
                {
                    href = "rId"+(++relationId);
                    sheetRels.Add(Relationship(href, "slide", $"slide{ids[destination]}.xml"));
                }
                tree.Add(mark.Style == "table"
                    ? Grid(i+3, mark, geometry, tagRel)
                    : Shape(i+3, mark, geometry.Box(mark.Bounds), tagRel, href, geometry.Scale));
            }
            var slide = Root(P + "sld", new XElement(P + "cSld", new XAttribute("name", sheet.Key), tree),
                new XElement(P + "clrMapOvr", new XElement(A + "masterClrMapping")));
            Add(slidePath, Format+"slide+xml", slide);
            parts.Add(RelationshipPart(slidePath), sheetRels);
        }

        Add(Presentation, Format+"presentation.main+xml", Root(P+"presentation",
            new XElement(P+"sldMasterIdLst", new XElement(P+"sldMasterId",
                new XAttribute("id", "2147483648"), new XAttribute(R+"id", "rId1"))),
            slideRefs,
            new XElement(P+"sldSz", new XAttribute("cx", Emu(1280)), new XAttribute("cy", Emu(720))),
            new XElement(P+"notesSz", new XAttribute("cx", Emu(720)), new XAttribute("cy", Emu(960))),
            new XElement(P+"custDataLst", new XElement(P+"custData", new XAttribute(R+"id", "rId2")))));
        parts.Add(RelationshipPart(Presentation), presentationRels);
        Relate("", Relationship("rId1", "officeDocument", Presentation));

        Add(Carrier, "application/xml", new XElement(BaselineNs+"baseline", new XAttribute("version", "1"),
            new XAttribute("encoding", "base64"), new XAttribute("sha256", baseline.Hash), Convert.ToBase64String(baseline.Payload)));
        Add(CarrierProps, DrawingFormat+"customXmlProperties+xml", new XElement(Ds+"datastoreItem",
            new XAttribute(Ds+"itemID", "{"+Guid.NewGuid().ToString("D").ToUpperInvariant()+"}"), new XElement(Ds+"schemaRefs")));
        Relate(Carrier, Relationship("rId1", "customXmlProps", "itemProps1.xml"));

        Add(SlideMaster, Format+"slideMaster+xml", Master());
        Add(SlideLayout, Format+"slideLayout+xml", Layout());
        Add(Theme, DrawingFormat+"theme+xml", ThemePart());
        Relate(SlideMaster, Relationship("rId1", "slideLayout", "../slideLayouts/slideLayout1.xml"),
            Relationship("rId2", "theme", "../theme/theme1.xml"));
        Relate(SlideLayout, Relationship("rId1", "slideMaster", "../slideMasters/slideMaster1.xml"));

        var data = Build(parts);
        Inspect(data, null, []);
        return new Export(data, baseline.Payload, scene.Diagnostics);
    }

    private static XElement Root(XName name, params object[] children) => new(name,
        new XAttribute(XNamespace.Xmlns+"p", P), new XAttribute(XNamespace.Xmlns+"a", A),
        new XAttribute(XNamespace.Xmlns+"r", R), children);

    private static long Emu(double pixels) => checked((long)Math.Round(pixels*EmuPerPixel));
    private static XElement Offset(XName element, Rect bounds) =>
        new(element, new XAttribute("x", Emu(bounds.X)), new XAttribute("y", Emu(bounds.Y)));
    private static XElement Extent(XName element, Rect bounds) =>
        new(element, new XAttribute("cx", Emu(bounds.Width)), new XAttribute("cy", Emu(bounds.Height)));
    private static XElement Transform(XName element, Rect bounds, double rotation = 0)
    {
        var transform = new XElement(element);
        if (rotation != 0)
            transform.SetAttributeValue("rot", Math.Round(rotation*60000));
        transform.Add(Offset(A+"off", bounds), Extent(A+"ext", bounds));
        return transform;
    }

    private static XElement Tree() => new(P+"spTree",
        new XElement(P+"nvGrpSpPr", new XElement(P+"cNvPr", new XAttribute("id", 1), new XAttribute("name", "")),
            new XElement(P+"cNvGrpSpPr"), new XElement(P+"nvPr")),
        new XElement(P+"grpSpPr", new XElement(A+"xfrm", Offset(A+"off", new Rect(0,0,0,0)),
            Extent(A+"ext", new Rect(0,0,0,0)), Offset(A+"chOff", new Rect(0,0,0,0)),
            Extent(A+"chExt", new Rect(0,0,0,0)))));

    private static XElement Native(string kind, int id, string name, string? tag, string? href, bool text = false)
    {
        var node = new XElement(P+"cNvPr", new XAttribute("id", id), new XAttribute("name", name));
        if (href is not null)
            node.Add(new XElement(A+"hlinkClick", new XAttribute(R+"id", href), new XAttribute("action", "ppaction://hlinksldjump")));
        var settings = new XElement(P+("cNv"+kind+"Pr"));
        if (text)
            settings.SetAttributeValue("txBox", 1);
        var properties = new XElement(P+"nvPr");
        if (tag is not null)
            properties.Add(new XElement(P+"custDataLst", new XElement(P+"tags", new XAttribute(R+"id", tag))));
        return new XElement(P+("nv"+kind+"Pr"), node, settings, properties);
    }

    private static XElement Fill(string color) => new(A+"solidFill", new XElement(A+"srgbClr", new XAttribute("val", color)));

    private static XElement Body(XName name, string text, double size, bool bold = false)
    {
        var style = new XElement(A+"rPr", new XAttribute("sz", Math.Round(Math.Max(600, size*100))),
            new XAttribute("b", bold ? 1 : 0), Fill("172F48"), new XElement(A+"latin", new XAttribute("typeface", "Aptos")));
        return new XElement(name, new XElement(A+"bodyPr", new XAttribute("anchor", "ctr"),
                new XAttribute("wrap", "square"), new XAttribute("lIns", Emu(3)), new XAttribute("rIns", Emu(2)),
                new XAttribute("tIns", Emu(2)), new XAttribute("bIns", Emu(2)), new XElement(A+"noAutofit")),
            new XElement(A+"lstStyle"), new XElement(A+"p", new XElement(A+"r", style, new XElement(A+"t", text))));
    }

    private static XElement Shape(int id, Mark mark, Rect display, string? tag, string? link, double scale)
    {
        var style = mark.Style;
        var color = style switch
        {
            "tag" => "CFECE8", "state" => "DCEAFF", "parallel" => "E1DDF9", "final" => "BCECD9", "history" => "FFF1C4", _ => null
        };
        var preset = style switch
        {
            "tag" => "homePlate", "state" or "parallel" => "roundRect", "final" or "history" => "ellipse", _ => "rect"
        };
        var rotation = mark.Observation["values"]?["rotation"] is JToken token ? Number(token) : 0;
        var drawing = style == "route";
        var line = new XElement(A+"ln", new XAttribute("w", 15875),
            drawing ? Fill("486980") : color is not null ? Fill("37586F") : new XElement(A+"noFill"));
        if (drawing)
            line.Add(new XElement(A+"tailEnd", new XAttribute("type", "triangle")));
        var properties = new XElement(P+"spPr", Transform(A+"xfrm", display, rotation),
            drawing ? Freeform(mark) : new XElement(A+"prstGeom", new XAttribute("prst", preset), new XElement(A+"avLst")),
            color is not null ? Fill(color) : new XElement(A+"noFill"), line);
        var result = new XElement(P+"sp", Native("Sp", id, mark.Key, tag, link, style is "text" or "title"), properties);
        if (!drawing && style != "frame")
            result.Add(Body(P+"txBody", mark.Caption, (style == "title" ? 25 : color is not null ? 14 : 11)*scale,
                style == "title" || (color is not null && style != "tag")));
        return result;
    }

    private static XElement Freeform(Mark mark)
    {
        var path = new XElement(A+"path", new XAttribute("w", Emu(mark.Bounds.Width)),
            new XAttribute("h", Emu(mark.Bounds.Height)), new XAttribute("fill", "none"));
        foreach (var command in mark.Commands!)
            path.Add(new XElement(A+command.Operation, command.Points.Select(point => new XElement(A+"pt",
                new XAttribute("x", Emu(point.X-mark.Bounds.X)), new XAttribute("y", Emu(point.Y-mark.Bounds.Y))))));
        return new XElement(A+"custGeom", new XElement(A+"pathLst", path));
    }

    private static XElement Grid(int id, Mark mark, Geometry geometry, string tag)
    {
        var values = (JObject)mark.Observation["values"]!;
        var wrappers = new XElement(A+"tbl", new XElement(A+"tblPr", new XAttribute("firstRow", 0)),
            new XElement(A+"tblGrid", values["column_widths"]!.Select(width =>
                new XElement(A+"gridCol", new XAttribute("w", Emu(Number(width)*geometry.Scale))))));
        var index = 0;
        foreach (var key in values["row_order"]!.Values<string>())
        {
            var row = new XElement(A+"tr", new XAttribute("h", Emu(Number(values["row_heights"]![key!])*geometry.Scale)));
            var cells = mark.Rows![key!];
            for (var i = 0; i < cells.Length; i++)
                row.Add(new XElement(A+"tc", Body(A+"txBody", cells[i], 11*geometry.Scale, i == 0),
                    new XElement(A+"tcPr", new XAttribute("marL", Emu(5*geometry.Scale)),
                        new XAttribute("marR", Emu(4*geometry.Scale)),
                        new XAttribute("marT", Emu(2*geometry.Scale)),
                        new XAttribute("marB", Emu(2*geometry.Scale)),
                        Fill(i == 0 ? "E6F1FB" : index % 2 == 0 ? "FFFFFF" : "F0F6FA"))));
            wrappers.Add(row);
            index++;
        }
        return new XElement(P+"graphicFrame", Native("GraphicFrame", id, mark.Key, tag, null),
            Transform(P+"xfrm", geometry.Box(mark.Bounds)), new XElement(A+"graphic",
                new XElement(A+"graphicData", new XAttribute("uri", "http://schemas.openxmlformats.org/drawingml/2006/table"), wrappers)));
    }

    private static XElement ColorMap() => new(P+"clrMap",
        new XAttribute("bg1","lt1"), new XAttribute("tx1","dk1"), new XAttribute("bg2","lt2"), new XAttribute("tx2","dk2"),
        new[] { "accent1","accent2","accent3","accent4","accent5","accent6","hlink","folHlink" }.Select(name => new XAttribute(name, name)));

    private static XElement Master() => Root(P+"sldMaster", new XElement(P+"cSld", Tree()), ColorMap(),
        new XElement(P+"sldLayoutIdLst",
            new XElement(P+"sldLayoutId", new XAttribute("id","2147483649"), new XAttribute(R+"id","rId1"))),
        new XElement(P+"txStyles", new XElement(P+"titleStyle"), new XElement(P+"bodyStyle"), new XElement(P+"otherStyle")));

    private static XElement Layout() => Root(P+"sldLayout", new XAttribute("type","blank"), new XAttribute("preserve",1),
        new XElement(P+"cSld", new XAttribute("name","Blank"), Tree()),
        new XElement(P+"clrMapOvr", new XElement(A+"masterClrMapping")));

    private static XElement ThemePart()
    {
        string[] keys = ["dk1","lt1","dk2","lt2","accent1","accent2","accent3","accent4","accent5","accent6","hlink","folHlink"];
        string[] colors = ["000000","FFFFFF","172F48","F0F6FA","37586F","486980","66A8A2","5A79A8",
            "9669AB","A37838","0B65B0","675481"];
        XElement Font(string name) => new(A+name, new XElement(A+"latin", new XAttribute("typeface","Aptos")),
            new XElement(A+"ea", new XAttribute("typeface","")), new XElement(A+"cs", new XAttribute("typeface","")));
        return Root(A+"theme", new XAttribute("name","scjson"),
            new XElement(A+"themeElements",
                new XElement(A+"clrScheme", new XAttribute("name","scjson"),
                    keys.Zip(colors, (key,color) => new XElement(A+key, new XElement(A+"srgbClr", new XAttribute("val",color))))),
                new XElement(A+"fontScheme", new XAttribute("name","Aptos"), Font("majorFont"), Font("minorFont")),
                new XElement(A+"fmtScheme", new XAttribute("name","scjson"),
                    new XElement(A+"fillStyleLst", Enumerable.Range(0,3).Select(_ => Fill("FFFFFF"))),
                    new XElement(A+"lnStyleLst", Enumerable.Range(0,3).Select(i =>
                        new XElement(A+"ln", new XAttribute("w", (i+1)*9525), Fill("37586F")))),
                    new XElement(A+"effectStyleLst", Enumerable.Range(0,3).Select(_ => new XElement(A+"effectStyle",new XElement(A+"effectLst")))),
                    new XElement(A+"bgFillStyleLst", Enumerable.Range(0,3).Select(_ => Fill("FFFFFF"))))));
    }
}
