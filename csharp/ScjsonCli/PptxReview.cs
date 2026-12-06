/*
Agent Name: cs-pptx-layout

Part of the scjson project.
Developed by Softoboros Technology Inc.
Licensed under the BSD 1-Clause License.
*/

using System.Globalization;
using System.Xml.Linq;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;
using static ScjsonCli.PptxPackage;
using static ScjsonCli.PptxScene;

namespace ScjsonCli;

/// <summary>Reads sheet-local native geometry and previews explicit layout changes.</summary>
internal static class PptxReview
{
    private const double Tolerance = 0.01 / 0.75;
    private static readonly Dictionary<string, string[]> RouteOperations = new(StringComparer.Ordinal)
    {
        ["moveTo"] = ["start"], ["lnTo"] = ["end"], ["cubicBezTo"] = ["first", "second", "end"]
    };
    private static readonly string[] BranchFields = ["tag", "label", "route"];
    private readonly record struct Matrix(double A, double B, double C, double D, double X, double Y)
    {
        public static Matrix operator *(Matrix left, Matrix right) => new(
            left.A*right.A+left.C*right.B, left.B*right.A+left.D*right.B,
            left.A*right.C+left.C*right.D, left.B*right.C+left.D*right.D,
            left.A*right.X+left.C*right.Y+left.X, left.B*right.X+left.D*right.Y+left.Y);

        internal Matrix Invert()
        {
            var determinant = A*D-B*C;
            if (Math.Abs(determinant) < 1e-12)
                throw Invalid("Singular sheet frame.");
            return new(D/determinant, -B/determinant, -C/determinant, A/determinant,
                (C*Y-D*X)/determinant, (B*X-A*Y)/determinant);
        }
        internal (double X, double Y) Map(double x, double y) => (A*x+C*y+X, B*x+D*y+Y);
    }

    internal sealed record Field(string Chart, string Kind, JArray Owner, string Name)
    {
        internal JObject Json => new() { ["chart"] = Chart, ["kind"] = Kind, ["owner"] = Owner.DeepClone(), ["name"] = Name };
        internal (string, string, string, string) Key => (Chart, Kind, Owner.ToString(Formatting.None), Name);
        public override string ToString() => $"{Kind} {Owner.ToString(Formatting.None)} {Name}";
    }
    private sealed record Observed(Field Field, JToken Actual, JToken AtExport, bool Physical, JObject? Seed = null);
    internal sealed record Change(Field Field, JToken? Before, JToken After, JObject? Seed);
    internal sealed record Result(JObject Document, IReadOnlyList<Change> Changes, JArray Conflicts, IReadOnlyList<string> Diagnostics)
    {
        internal JObject Apply(IEnumerable<int> selected)
        {
            var clone = (JObject)Document.DeepClone();
            foreach (var index in selected.Distinct().Order())
                Write(clone, Changes[index-1]);
            return clone;
        }

        internal JObject Report(Inspection inspection) => new()
        {
            ["views"] = new JArray(inspection.Baseline.Views), ["scope"] = inspection.Scope,
            ["changes"] = new JArray(Changes.Select((change, i) => new JObject
            {
                ["id"] = i+1, ["field"] = change.Field.Json, ["before"] = change.Before?.DeepClone(), ["after"] = change.After.DeepClone()
            })),
            ["conflicts"] = Conflicts.DeepClone(), ["diagnostics"] = new JArray(Diagnostics)
        };
    }

    private static InvalidDataException Invalid(string message) => new(message);
    private static bool Recoverable(Exception error) => error is InvalidDataException or ArgumentException or
        InvalidOperationException or FormatException or ArithmeticException or JsonException or KeyNotFoundException;

    internal static Result Read(Inspection inspection, JObject original, JObject document)
    {
        if (!JToken.DeepEquals(Behavior(original, "root"), Behavior(document, "root")))
            return new Result(document, [], [], [$"Stale chart behavior for {inspection.Baseline.Roots[0]}."]);
        var observationToken = inspection.Baseline.Manifest["positions"]?["observations"];
        var observations = observationToken switch
        {
            null => new JObject(),
            JObject obj => obj,
            _ => throw Error("invalid-layout-observations")
        };
        foreach (var property in observations.Properties())
            if (!inspection.Baseline.Objects.ContainsKey(property.Name) ||
                property.Value is not JObject entry || entry["kind"]?.Type != JTokenType.String)
                throw Error("invalid-layout-observations");

        var frames = new Dictionary<string, Matrix?>(StringComparer.Ordinal);
        var diagnostics = new List<string>();
        foreach (var (key, binding) in inspection.Bindings)
        {
            if ((string?)observations[key]?["kind"] != "frame")
                continue;
            var sheet = Sheet(binding);
            if (frames.ContainsKey(sheet))
            {
                frames[sheet] = null;
                diagnostics.Add($"{key}: duplicate sheet frame.");
                continue;
            }
            try
            {
                var dimensions = Array(observations[key]!["dimensions"], "frame dimensions");
                var (matrix, w, h) = Native(binding.Shape);
                var width = Number(dimensions[0]);
                var height = Number(dimensions[1]);
                if (Math.Min(Math.Min(w,h),Math.Min(width,height)) <= 0)
                    throw Invalid("Singular sheet frame.");
                frames[sheet] = (matrix * new Matrix(w/width, 0, 0, h/height, 0, 0)).Invert();
            }
            catch (Exception error) when (Recoverable(error))
            {
                frames[sheet] = null;
                diagnostics.Add($"{key}: {error.Message}");
            }
        }

        var proposed = new Dictionary<(string, string, string, string), List<Observed>>();
        foreach (var (key, binding) in inspection.Bindings)
        {
            if (observations[key] is not JObject observation || (string?)observation["kind"] == "frame")
                continue;
            var issues = new List<string>();
            try
            {
                if (frames.GetValueOrDefault(Sheet(binding)) is not Matrix frame)
                    throw Invalid("An intact sheet frame is required.");
                if ((string?)observation["kind"] == "tag")
                    CheckPair(inspection.Baseline, binding.Descriptor);
                var measured = Measure(binding, observation, frame, issues).ToArray();
                foreach (var value in measured)
                {
                    if (!Changed(value.Actual, value.AtExport, value.Physical))
                        continue;
                    if (!proposed.TryGetValue(value.Field.Key, out var group))
                        proposed.Add(value.Field.Key, group = []);
                    group.Add(value);
                }
            }
            catch (Exception error) when (Recoverable(error))
            {
                issues.Add(error.Message);
            }
            diagnostics.AddRange(issues.Select(issue => $"{key}: {issue}"));
        }

        var changes = new List<Change>();
        var conflicts = new JArray();
        foreach (var group in proposed.Values)
        {
            var candidate = group.FirstOrDefault(item => !item.Physical) ?? group[0];
            var field = candidate.Field;
            try
            {
                var atExport = Saved(original, field);
                var current = Saved(document, field);
                if (BranchFields.Contains(field.Kind))
                    AssertBranchIdentity(original, document, field);
                var conflict = group.Any(value => Changed(value.Actual, candidate.Actual, candidate.Physical || value.Physical));
                if (!conflict && current is not null && !Changed(candidate.Actual, current, candidate.Physical))
                    continue;
                if (conflict || Changed(current, atExport, false))
                {
                    diagnostics.Add(conflict ? $"{field}: conflicting edits between views."
                        : $"{field}: position changed in both the chart and deck.");
                    conflicts.Add(new JObject { ["field"] = field.Json, ["chart_value"] = current?.DeepClone(),
                        ["deck_values"] = new JArray(group.Select(value => value.Actual.DeepClone())) });
                    continue;
                }
                var seed = group.Select(value => value.Seed).LastOrDefault(value => value is not null);
                if (BranchFields.Contains(field.Kind) && seed is not null)
                {
                    var (comparison, _) = DrawingHalf((JObject)document.DeepClone(), field, seed);
                    BranchPoint(comparison, field, seed);
                }
                changes.Add(new Change(field, current, candidate.Actual, seed));
            }
            catch (Exception error) when (Recoverable(error))
            {
                diagnostics.Add($"{field}: {error.Message}");
            }
        }
        return new Result(document, changes, conflicts, diagnostics);
    }

    private static string Sheet(Binding binding) => string.Join('\0', binding.Slide,
        (string?)binding.Descriptor["chart"], (string?)binding.Descriptor["view"], (string?)binding.Descriptor["sheet"]);

    private static bool Numeric(JToken? token) => token?.Type is JTokenType.Integer or JTokenType.Float;

    private static bool Changed(JToken? actual, JToken? expected, bool physical)
    {
        if (Numeric(actual) && Numeric(expected))
            return Math.Abs((double)actual!-(double)expected!) > (physical ? Tolerance : 0);
        if (actual is JObject left && expected is JObject right)
            return left.Count != right.Count || left.Properties().Any(property =>
                !right.ContainsKey(property.Name) || Changed(property.Value, right[property.Name], physical));
        if (actual is JArray first && expected is JArray second)
            return first.Count != second.Count || first.Zip(second).Any(pair => Changed(pair.First,pair.Second,physical));
        return !JToken.DeepEquals(actual, expected);
    }

    private static void CheckPair(Baseline baseline, JObject descriptor)
    {
        var peers = Array(baseline.Pairs[String(descriptor["pair"],"pair")], "tag peers");
        var host = Object(descriptor["host"], "tag host");
        foreach (var member in peers)
        {
            var item = Object(baseline.Objects[String(member,"pair member")], "pair descriptor");
            var peer = Object(item["host"], "peer host");
            var direction = (string?)item["role"] == "OUTPUT" ? "outgoing" : "incoming";
            if ((string?)peer["direction"] != direction ||
                new[] { "source", "transition", "target", "target_id" }.Any(key => !JToken.DeepEquals(peer[key],host[key])))
                throw Invalid("Paired tags do not identify the same authored branch.");
        }
    }

    private static double Value(XElement node, XName name) =>
        long.TryParse(Attr(node, name), NumberStyles.Integer, CultureInfo.InvariantCulture, out var value)
            ? value : throw Invalid($"Invalid native transform {name.LocalName}.");

    private static (double, double) Pair(XElement node, string part, string a, string b)
    {
        var child = node.Element(A+part) ?? throw Invalid($"Missing native transform {part}.");
        return (Value(child,a)/PptxWriter.EmuPerPixel, Value(child,b)/PptxWriter.EmuPerPixel);
    }

    private static (Matrix, double, double) Transform(XElement shape, bool group)
    {
        var node = shape.Element(P+"spPr")?.Element(A+"xfrm") ?? shape.Element(P+"grpSpPr")?.Element(A+"xfrm")
            ?? shape.Element(P+"xfrm") ?? throw Invalid("Missing native object transform.");
        var (x,y) = Pair(node,"off","x","y");
        var (w,h) = Pair(node,"ext","cx","cy");
        var tx = (string?)node.Attribute("flipH") is "1" or "true" ? -1 : 1;
        var ty = (string?)node.Attribute("flipV") is "1" or "true" ? -1 : 1;
        var phi = ((double?)node.Attribute("rot") ?? 0)/60000*Math.PI/180;
        var ca = Math.Cos(phi); var sa = Math.Sin(phi);
        double a = ca*tx, b = sa*tx, c = -sa*ty, d = ca*ty;
        var transform = new Matrix(a,b,c,d,x+w/2-(a*w+c*h)/2,y+h/2-(b*w+d*h)/2);
        if (group)
        {
            var (u,v) = Pair(node,"chOff","x","y");
            var (cw,ch) = Pair(node,"chExt","cx","cy");
            if (Math.Min(cw,ch) <= 0)
                throw Invalid("Singular enclosing group.");
            transform *= new Matrix(w/cw,0,0,h/ch,-u*w/cw,-v*h/ch);
        }
        return (transform,w,h);
    }

    private static (Matrix, double, double) Native(XElement shape)
    {
        var (transform,w,h) = Transform(shape,false);
        foreach (var group in shape.Ancestors(P+"grpSp"))
            transform = Transform(group,true).Item1 * transform;
        return (transform,w,h);
    }

    private static string Cell(XElement cell) => string.Concat(cell.Descendants(A+"t").Select(item => item.Value));
    private static double Round(double number) => Math.Round(number,8);

    private static JArray BranchOwner(JObject host) => new(
        Array(host["source"],"transition source").DeepClone(), (int)host["transition"]!, (int)host["target"]!,
        String(host["target_id"],"target"), String(host["direction"],"direction"));

    private static IEnumerable<Observed> Measure(Binding binding, JObject observation, Matrix frame, List<string> issues)
    {
        var item = binding.Descriptor;
        var host = Object(item["host"],"host");
        var chart = String(item["chart"],"chart");
        var kind = String(observation["kind"],"observation kind");
        var values = Object(observation["values"],"observation values");
        if (values["caption"] is JToken caption && Cell(binding.Shape) != (string?)caption)
            issues.Add("Chart-derived caption changed.");
        if (kind == "caption")
            yield break;
        var (transform,w,h) = Native(binding.Shape);
        var local = frame * transform;
        var seed = observation["seed"] as JObject;
        if (kind == "route")
        {
            var (commands, points) = Route(binding.Shape, local, w, h);
            if (!JToken.DeepEquals(commands, values["commands"]))
                throw Invalid("The route changes its segment sequence.");
            var expected = Object(values["points"],"expected route points");
            if (!expected.Properties().Select(point => point.Name).ToHashSet().SetEquals(points.Properties().Select(point => point.Name)))
                throw Invalid("The route changes its segment sequence.");
            foreach (var point in points.Properties())
                yield return new Observed(new Field(chart,kind,BranchOwner(host),point.Name),point.Value,expected[point.Name]!,true,seed);
            yield break;
        }
        var sx = Math.Sqrt(local.A*local.A+local.B*local.B);
        var sy = Math.Sqrt(local.C*local.C+local.D*local.D);
        var angle = (values["rotation"] is JToken rotation ? Number(rotation) : 0)*Math.PI/180;
        var c = Math.Cos(angle); var s = Math.Sin(angle);
        if (Math.Min(sx,sy) <= 0 || new[] { Math.Abs(local.A/sx-c), Math.Abs(local.B/sx-s),
                Math.Abs(local.C/sy+s), Math.Abs(local.D/sy-c) }.Max() > 1e-6)
            throw Invalid("The object changes orientation relative to its sheet.");
        var origin = Point(Round(local.X+(local.A*w+local.C*h-sx*w)/2),
            Round(local.Y+(local.B*w+local.D*h-sy*h)/2));
        if (values["size"] is JToken size && Changed(new JArray(Round(w*sx),Round(h*sy)),size,true))
            throw Invalid("The object changes size relative to its sheet.");
        if (kind == "table")
        {
            foreach (var value in TableValues(chart, host, binding.Shape, observation, values, origin, local, issues))
                yield return value;
            yield break;
        }
        var axes = kind switch
        {
            "state" => ((JArray?)values["axes"] ?? new JArray(Axes)).Values<string>().OfType<string>(),
            "label" or "tag" => Axes.AsEnumerable(),
            _ => throw Invalid($"Unsupported editable object kind {kind}.")
        };
        var owner = kind == "state" ? (JArray)Array(host["state"],"state").DeepClone() : BranchOwner(host);
        foreach (var axis in axes)
        {
            if (!Axes.Contains(axis))
                throw Invalid("Unknown coordinate axis.");
            yield return new Observed(new Field(chart,kind,owner,axis), origin[axis]!, values["origin"]![axis]!, true,seed);
        }
    }

    private static (JArray Commands, JObject Points) Route(XElement shape, Matrix local, double w, double h)
    {
        var paths = shape.Descendants(A+"path").ToArray();
        if (paths.Length != 1)
            throw Invalid("Expected one editable freeform path.");
        var path = paths[0];
        var pathWidth = Value(path,"w"); var pathHeight = Value(path,"h");
        if (Math.Min(pathWidth,pathHeight) <= 0)
            throw Invalid("Invalid freeform coordinate extent.");
        var commands = new JArray();
        var points = new JObject();
        foreach (var command in path.Elements())
        {
            var kind = command.Name.LocalName;
            var vertices = command.Elements(A+"pt").ToArray();
            if (command.Name.Namespace != A || !RouteOperations.TryGetValue(kind,out var names) ||
                names.Length != vertices.Length || ((commands.Count == 0) != (kind == "moveTo")))
                throw Invalid("Unsupported freeform segment sequence.");
            for (var i=0; i<names.Length; i++)
            {
                var key = commands.Count == 0 ? names[i] : $"{commands.Count-1}.{names[i]}";
                var (x,y) = local.Map(Value(vertices[i],"x")*w/pathWidth,Value(vertices[i],"y")*h/pathHeight);
                points[$"{key}.x"] = Round(x);
                points[$"{key}.y"] = Round(y);
            }
            commands.Add(kind);
        }
        return (commands,points);
    }

    private static IEnumerable<Observed> TableValues(string chart, JObject host, XElement shape, JObject observation,
        JObject values, JObject origin, Matrix local, List<string> issues)
    {
        var tables = shape.Descendants(A+"tbl").ToArray();
        if (tables.Length != 1)
            throw Invalid("Expected one editable native table.");
        var table = tables[0];
        var grid = table.Element(A+"tblGrid") ?? throw Invalid("Missing native column grid.");
        var widths = grid.Elements(A+"gridCol").Select(column => Round(Value(column,"w")/PptxWriter.EmuPerPixel*local.A)).ToArray();
        var rows = new Dictionary<string,XElement[]>(StringComparer.Ordinal);
        var heights = new JObject();
        foreach (var row in table.Elements(A+"tr"))
        {
            var cells = row.Elements(A+"tc").ToArray();
            if (cells.Length != widths.Length || cells.Length == 0)
                throw Invalid("Unexpected native table cell count.");
            var key = Cell(cells[0]).Trim();
            if (key.Length == 0 || !rows.TryAdd(key,cells))
                throw Invalid("Missing or duplicate native table row identity.");
            heights.Add(key,Round(Value(row,"h")/PptxWriter.EmuPerPixel*local.D));
        }
        if (!rows.Keys.ToHashSet().SetEquals(Array(values["row_order"],"row order").Select(item => String(item,"row ID"))) ||
            widths.Length != Array(values["column_widths"],"column widths").Count)
            throw Invalid("The native table no longer covers the reviewed rows and columns.");
        if (observation["captions"] is JObject captions)
            foreach (var row in captions.Properties())
                if (Object(row.Value,"table captions").Properties().Any(property =>
                        Cell(rows[row.Name][int.Parse(property.Name,CultureInfo.InvariantCulture)]) != (string?)property.Value))
                    issues.Add($"Chart-derived table text changed in {row.Name}.");
        var owner = new JArray(String(host["table"],"table ID"));
        foreach (var (name, value) in new (string,JToken)[]
                 { ("origin",origin),("row_order",new JArray(rows.Keys)),("column_widths",new JArray(widths)),("row_heights",heights) })
            yield return new Observed(new Field(chart,"table",owner,name),value,values[name]!,name != "row_order");
        foreach (var cell in Items(observation,"coordinate_cells"))
        {
            var row = String(cell["row"],"coordinate row");
            var axis = String(cell["axis"],"coordinate axis");
            var column = (int)cell["column"]!;
            if (!Axes.Contains(axis) || column <= 0 || column >= widths.Length)
                throw Invalid("Invalid coordinate cell mapping.");
            var raw = Cell(rows[row][column]);
            if (!decimal.TryParse(raw,NumberStyles.Float,CultureInfo.InvariantCulture,out var actual) ||
                Math.Abs(actual) > 100000000)
            {
                issues.Add($"Invalid {axis} coordinate in row {row}.");
                continue;
            }
            yield return new Observed(new Field(chart,"state",(JArray)Array(cell["state"],"state").DeepClone(),axis),
                new JValue(actual),new JValue(Number(cell["baseline"])),false);
        }
    }

    private static JObject StateAt(JObject chart, JArray path)
    {
        var owner = chart;
        if (path.Count == 0)
            throw Invalid("A state locator must give its scoped ID path.");
        foreach (var entry in path)
        {
            var part = String(entry,"state locator");
            if (part.StartsWith('@'))
            {
                var words = part[1..].Split(':');
                if (words.Length != 2 || !StateKinds.Contains(words[0]) || !int.TryParse(words[1],out var index) || index < 0)
                    throw Invalid("Invalid anonymous state locator.");
                var child = Items(owner,words[0]).ElementAtOrDefault(index);
                if (child is null || !string.IsNullOrEmpty((string?)child["id"]))
                    throw Invalid("Anonymous state identity changed.");
                owner = child;
                continue;
            }
            var matches = StateKinds.SelectMany(kind => Items(owner,kind)).Where(child => (string?)child["id"] == part).ToArray();
            if (matches.Length != 1)
                throw Invalid($"State identity is missing or ambiguous: {part}.");
            owner = matches[0];
        }
        return owner;
    }

    private static JObject TransitionAt(JObject chart, Field field)
    {
        var source = StateAt(chart,Array(field.Owner[0],"transition source"));
        var ordinal = (int)field.Owner[1];
        var targetIndex = (int)field.Owner[2];
        var target = String(field.Owner[3],"target ID");
        var transition = Items(source,"transition").ElementAtOrDefault(ordinal) ?? throw Invalid("Transition identity is ambiguous.");
        var targets = Array(transition["target"],"targets").Values<string>().ToArray();
        if (targetIndex < 0 || targetIndex >= targets.Length || targets[targetIndex] != target || targets.Count(id => id == target) != 1)
            throw Invalid("Ambiguous transition target mapping.");
        return transition;
    }

    private static (JObject Half, Action Save) DrawingHalf(JObject chart, Field field, JObject? seed)
    {
        var transition = TransitionAt(chart,field);
        var direction = String(field.Owner[4],"branch direction");
        if (direction is not ("local" or "outgoing" or "incoming"))
            throw Invalid("Invalid branch tag direction.");
        var original = Attrs(transition)[Drawing];
        var drawing = Metadata(transition,Drawing,new JObject { ["version"] = 1, ["branches"] = new JArray() });
        var branches = Array(drawing["branches"],"drawing branches");
        var target = String(field.Owner[3],"target");
        var matches = branches.OfType<JObject>().Where(branch => (string?)branch["target"] == target).ToArray();
        if (matches.Length > 1)
            throw Invalid("Expected one drawing branch per authored target.");
        var root = matches.FirstOrDefault();
        if (seed is not null)
        {
            var sheets = Object(seed["sheets"],"geometry seed sheets");
            if (root is null)
                branches.Add(root = new JObject { ["target"] = target });
            foreach (var item in sheets.Properties())
            {
                if (root[item.Name] is not JObject)
                    root[item.Name] = new JObject { ["sheet"] = item.Value.DeepClone() };
                if (!JToken.DeepEquals(root[item.Name]?["sheet"],item.Value) ||
                    (root.ContainsKey("local") && sheets.Count > 1))
                    throw Invalid("The authored drawing uses another sheet.");
            }
        }
        void Save()
        {
            if (original is not JObject)
                EditableAttrs(transition)[Drawing] = drawing.ToString(Formatting.None);
        }
        return (root?[direction] as JObject ?? new JObject(), Save);
    }

    private static JObject? BranchPoint(JObject half, Field field, JObject? seed)
    {
        if (field.Kind == "tag")
        {
            if (seed is not null)
                half["tag"] ??= seed["geometry"]!.DeepClone();
            return half["tag"]?["origin"] as JObject;
        }
        if (field.Kind == "label")
        {
            if (seed is not null)
                half["label"] ??= seed["geometry"]!.DeepClone();
            return half["label"] as JObject;
        }
        if (seed is not null)
            half["path"] ??= seed["geometry"]!.DeepClone();
        if (half["path"] is not JObject path)
            return null;
        var components = field.Name.Split('.');
        return (components.Length == 2 ? path[components[0]] :
            path["segments"]?[int.Parse(components[0],CultureInfo.InvariantCulture)]?[components[1]]) as JObject;
    }

    private static JObject TableLayout(JObject chart) =>
        Metadata(chart,Table,new JObject { ["version"] = 1, ["tables"] = new JObject() });

    private static JToken? Saved(JObject chart, Field field)
    {
        if (field.Kind == "state")
            return Coordinate(StateAt(chart,field.Owner),field.Name) is double coordinate ? new JValue(coordinate) : null;
        if (field.Kind == "table")
            return TableLayout(chart)["tables"]?[String(field.Owner[0],"table owner")]?[field.Name];
        var point = BranchPoint(DrawingHalf(chart,field,null).Half,field,null);
        return point?[field.Name.Split('.')[^1]] is JToken value ? new JValue(Number(value)) : null;
    }

    private static JObject EditableAttrs(JObject host)
    {
        if (host["other_attributes"] is not JObject attributes)
            host["other_attributes"] = attributes = [];
        return attributes;
    }

    private static void Write(JObject chart, Change change)
    {
        var field = change.Field;
        if (field.Kind == "state")
        {
            var attrs = EditableAttrs(StateAt(chart,field.Owner));
            var value = Number(change.After);
            var found = false;
            foreach (var key in Aliases(field.Name).Where(attrs.ContainsKey).ToArray())
            {
                attrs[key] = attrs[key]!.Type == JTokenType.String ? new JValue(Plain(value)) : new JValue(value);
                found = true;
            }
            if (attrs["position"] is JObject point)
            {
                point[field.Name] = point[field.Name]?.Type == JTokenType.String ? new JValue(Plain(value)) : new JValue(value);
                found = true;
            }
            else if (attrs["position"]?.Type == JTokenType.String)
            {
                var parts = ((string)attrs["position"]!).Split(',');
                parts[field.Name == "x" ? 0 : 1] = Plain(value);
                attrs["position"] = string.Join(',',parts);
                found = true;
            }
            if (!found)
                attrs["position_"+field.Name] = Plain(value);
            return;
        }
        if (field.Kind == "table")
        {
            var layout = TableLayout(chart);
            var tables = Object(layout["tables"],"tables");
            var key = String(field.Owner[0],"table owner");
            if (tables[key] is not JObject page)
                tables[key] = page = [];
            page[field.Name] = change.After.DeepClone();
            if (Attrs(chart)[Table] is not JObject)
                EditableAttrs(chart)[Table] = layout.ToString(Formatting.None);
            return;
        }
        var (half,save) = DrawingHalf(chart,field,change.Seed);
        var geometry = BranchPoint(half,field,change.Seed) ?? throw Invalid("Missing authored point.");
        geometry[field.Name.Split('.')[^1]] = change.After.DeepClone();
        save();
    }

    private static JObject Behavior(JObject chart, string owner)
    {
        var result = (JObject)chart.DeepClone();
        void Clean(JObject node, string kind)
        {
            if (node["other_attributes"] is JObject attributes)
            {
                string[] keys = kind switch
                {
                    "root" => [Table], "transition" => [Drawing], _ => ["position",..Aliases("x"),..Aliases("y")]
                };
                foreach (var key in keys)
                    attributes.Remove(key);
                if (attributes.Count == 0)
                    node.Remove("other_attributes");
            }
            foreach (var childKind in StateKinds.Append("transition"))
                foreach (var child in Items(node,childKind))
                    Clean(child,childKind);
        }
        Clean(result,owner);
        return result;
    }

    private static void AssertBranchIdentity(JObject original, JObject current, Field field)
    {
        var path = Array(field.Owner[0],"branch source");
        var order = (int)field.Owner[1];
        var oldSiblings = Items(StateAt(original,path),"transition").ToArray();
        var newSiblings = Items(StateAt(current,path),"transition").ToArray();
        var identity = Behavior(oldSiblings[order],"transition");
        var peers = oldSiblings.Select((item,index) => (item,index)).Where(pair =>
            JToken.DeepEquals(Behavior(pair.item,"transition"),identity)).ToArray();
        if (peers.Length > 1 && peers.Any(peer => !JToken.DeepEquals(peer.item,newSiblings[peer.index])))
            throw Invalid("Ambiguous transition order for indistinguishable siblings.");
        if (field.Kind != "route")
            return;
        string?[] Order(JObject chart) => DrawingHalf(chart,field,null).Half["path"] is JObject pathObject
            ? Items(pathObject,"segments").Select(segment => (string?)segment["kind"]).ToArray() : [];
        if (!Order(original).SequenceEqual(Order(current)))
            throw Invalid("The current chart changes the route's segment sequence.");
    }
}
