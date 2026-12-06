/*
Agent Name: cs-pptx-scene

Part of the scjson project.
Developed by Softoboros Technology Inc.
Licensed under the BSD 1-Clause License.
*/

using System.Globalization;
using Newtonsoft.Json.Linq;
using static ScjsonCli.PptxPackage;

namespace ScjsonCli;

/// <summary>Builds editable tabular and bubble sheets from canonical chart data.</summary>
internal sealed class PptxScene
{
    internal const double FrameWidth = 1168;
    internal const double FrameHeight = 606;
    internal const int StateWidth = 178;
    internal const int StateHeight = 64;
    private const int TagWidth = 142;
    private const int TagHeight = 30;
    internal const string ChartId = "CHART";
    internal const string Drawing = "transition_drawing";
    internal const string Table = "pptx_table_layout";
    internal static readonly string[] Axes = ["x", "y"];
    internal static readonly string[] StateKinds = ["state", "parallel", "final", "history"];
    private static readonly double[] Widths = [76, 186, 68, 68, 135, 158, 181];
    private static readonly string[] Header = ["ID", "State / source", "X", "Y", "Event / kind", "Guard", "Target / invoke"];
    internal static readonly Dictionary<string, string[]> ViewModes = new(StringComparer.Ordinal)
    {
        ["tabular"] = ["TABULAR"], ["bubble"] = ["BUBBLE"], ["both"] = ["TABULAR", "BUBBLE"]
    };

    internal sealed record Rect(double X, double Y, double Width, double Height);
    internal sealed record RouteCommand(string Operation, IReadOnlyList<(string Name, double X, double Y)> Points);
    internal sealed record Mark(string Key, string Role, JObject Host, JObject Observation, Rect Bounds,
        string Style, string Caption = "", Sheet? Link = null, string? Pair = null,
        IReadOnlyList<RouteCommand>? Commands = null, IReadOnlyDictionary<string, string[]>? Rows = null);
    internal sealed class Sheet(string key, string view, string title)
    {
        internal string Key { get; } = key;
        internal string View { get; } = view;
        internal string Title { get; } = title;
        internal List<Mark> Marks { get; } = [];
        internal Dictionary<string, int> TagCounts { get; } = new(StringComparer.Ordinal);
    }

    private sealed class State(string key, string[] path, string kind, JObject raw, JObject origin,
        IReadOnlyList<string> axes, Sheet bubble)
    {
        internal string Key { get; } = key;
        internal string[] Path { get; } = path;
        internal string Kind { get; } = kind;
        internal JObject Raw { get; } = raw;
        internal JObject Origin { get; } = origin;
        internal IReadOnlyList<string> Axes { get; } = axes;
        internal Sheet Bubble { get; } = bubble;
        internal Sheet? Detail { get; set; }
        internal Sheet? Tabular { get; set; }
        internal string Title => string.Join(" / ", Path);
        internal string? Owner => Path.Length > 1 ? Path[^2] : null;
    }

    private sealed record Branch(State Source, int Ordinal, int TargetIndex, string TargetId, JObject Transition);

    private readonly JObject document;
    private readonly List<State> states = [];
    private readonly Dictionary<string, List<State>> byId = new(StringComparer.Ordinal);
    private readonly List<Sheet> bubbles = [];
    private readonly List<Sheet> tables = [];
    private readonly string title;
    internal List<string> Diagnostics { get; } = [];
    internal JObject Pairs { get; } = [];
    internal IReadOnlyList<Sheet> Sheets { get; }
    internal string[] Views { get; }

    internal PptxScene(JObject document, string view)
    {
        this.document = document;
        if (!ViewModes.TryGetValue(view, out var views))
            throw Error("invalid-view", view);
        Views = views;
        title = Text((string?)document["name"] ?? "Statechart");
        Index(document, []);
        if (Views.Contains("TABULAR"))
            Tabular();
        if (Views.Contains("BUBBLE"))
            Bubble();
        Sheets = [.. tables, .. (Views.Contains("BUBBLE") ? bubbles : [])];
    }

    internal static JObject Point(double x, double y) => new() { ["x"] = x, ["y"] = y };
    internal static double Number(JToken? token) =>
        token is JValue && (token.Type is JTokenType.String or JTokenType.Integer or JTokenType.Float) &&
        double.TryParse(token.Value<string>(), NumberStyles.Float, CultureInfo.InvariantCulture, out var value) && double.IsFinite(value) &&
        Math.Abs(value) <= 100000000 ? value : throw Error("invalid-layout", "Expected a finite coordinate.");
    internal static string Plain(double value) => value.ToString("0.################", CultureInfo.InvariantCulture);
    internal static string Text(string text) => string.Join(' ', text.Split((char[]?)null, StringSplitOptions.RemoveEmptyEntries));
    internal static JObject Attrs(JObject raw) => raw["other_attributes"] as JObject ?? new JObject();

    internal static string[] Aliases(string axis) =>
        ["position_" + axis, "POSITION_" + axis.ToUpperInvariant(), "position" + axis.ToUpperInvariant(),
            "pos_" + axis, "pos" + axis.ToUpperInvariant()];

    internal static double? Coordinate(JObject raw, string axis)
    {
        var attrs = Attrs(raw);
        var numbers = Aliases(axis).Select(key => attrs[key]).Where(token => token is not null).Select(Number).ToList();
        if (attrs["position"] is JObject point)
            numbers.Add(Number(point[axis]));
        else if (attrs["position"]?.Type == JTokenType.String)
        {
            var parts = ((string)attrs["position"]!).Split(',');
            if (parts.Length != 2)
                throw Error("invalid-layout", "Expected two position coordinates.");
            numbers.Add(Number(new JValue(parts[axis == "x" ? 0 : 1])));
        }
        if (numbers.Distinct().Count() > 1)
            throw Error("invalid-layout", $"Conflicting state {axis} position spellings.");
        return numbers.Count == 0 ? null : numbers[0];
    }

    internal static JObject Metadata(JObject host, string key, JObject fallback)
    {
        var value = Attrs(host)[key];
        var result = value switch
        {
            null => fallback,
            JObject obj => obj,
            JValue str when str.Type == JTokenType.String => JObject.Parse((string)str!),
            _ => throw Error("invalid-layout", $"Expected a {key} object.")
        };
        if ((int?)result["version"] != 1)
            throw Error("invalid-layout", $"Expected version 1 {key}.");
        return result;
    }

    internal static IEnumerable<JObject> Items(JObject owner, string field) =>
        (owner[field] as JArray ?? []).OfType<JObject>();

    private static IEnumerable<(string Kind, int Ordinal, JObject Raw)> Children(JObject owner)
    {
        var remaining = StateKinds.ToDictionary(kind => kind, kind => new Queue<(int, JObject)>(
            Items(owner, kind).Select((child, index) => (index, child))));
        if ((owner["state_order"] ?? owner["region_order"]) is JArray order)
        {
            foreach (var value in order.Values<string>())
            {
                if (value is null || !remaining.TryGetValue(value, out var candidates) || !candidates.TryDequeue(out var entry))
                    throw Error("invalid-chart", "Invalid structural order.");
                yield return (value, entry.Item1, entry.Item2);
            }
        }
        foreach (var kind in StateKinds)
            foreach (var (ordinal, raw) in remaining[kind])
                yield return (kind, ordinal, raw);
    }

    private Sheet? Index(JObject node, string[] scope)
    {
        var children = Children(node).ToArray();
        if (children.Length == 0 && scope.Length != 0)
            return null;
        var hasAuthored = children.Any(child => Attrs(child.Raw).Count > 0 ||
            Items(child.Raw, "transition").Any(t => Attrs(t).ContainsKey(Drawing)));
        var pageSize = hasAuthored ? Math.Max(8, children.Length) : 8;
        var local = new List<State>();
        var pages = new List<Sheet>();
        for (var index = 0; index < children.Length; index++)
        {
            var (kind, ordinal, child) = children[index];
            var slot = index % pageSize;
            if (slot == 0)
            {
                var name = scope.Length == 0 ? "Overview" : Text(string.Join(" / ", scope));
                if (pages.Count != 0)
                    name += $" · {pages.Count + 1}";
                var sheet = new Sheet($"B-{bubbles.Count + 1:000}", "BUBBLE", title + " · " + name);
                pages.Add(sheet);
                bubbles.Add(sheet);
            }
            var id = (string?)child["id"];
            string[] path = [.. scope, string.IsNullOrEmpty(id) ? $"@{kind}:{ordinal}" : id];
            var origin = Point(258 + slot % 3 * 244, 74 + slot / 3 * 160);
            var axes = new List<string>();
            foreach (var axis in Axes)
            {
                try
                {
                    if (Coordinate(child, axis) is double fixedAxis)
                        origin[axis] = fixedAxis;
                    axes.Add(axis);
                }
                catch (InvalidDataException error)
                {
                    Diagnostics.Add($"{string.Join(" / ", path)}: {error.Message}");
                }
            }
            var state = new State($"S{states.Count + 1:0000}", path, kind, child, origin, axes, pages[^1]);
            states.Add(state);
            local.Add(state);
            if (!string.IsNullOrEmpty(id))
            {
                if (!byId.TryGetValue(id, out var matches))
                    byId.Add(id, matches = []);
                matches.Add(state);
            }
        }
        if (pages.Count == 0)
        {
            pages.Add(new Sheet("B-001", "BUBBLE", title + " · Overview"));
            bubbles.Add(pages[0]);
        }
        foreach (var child in local)
            child.Detail = Index(child.Raw, child.Path);
        return pages[0];
    }

    private State? Target(Branch branch)
    {
        if (byId.TryGetValue(branch.TargetId, out var choices) && choices.Count == 1)
            return choices[0];
        Diagnostics.Add($"{branch.Source.Title}: target '{branch.TargetId}' is missing or ambiguous.");
        return null;
    }

    private static string[] Targets(JObject transition) =>
        (transition["target"] as JArray ?? []).Values<string>().OfType<string>().ToArray();
    private static string Event(JObject transition) =>
        Text(string.IsNullOrEmpty((string?)transition["event"]) ? "(automatic)" : (string)transition["event"]!);
    private static string Invoke(JObject invoke) =>
        Text((string?)invoke["src"] ?? (string?)invoke["srcexpr"] ?? "(inline or host supplied)");
    private static string RowKey(State state, int ordinal) => $"T-{state.Key}-{ordinal + 1:000}";
    private static JObject Host(Branch branch, string direction) => new()
    {
        ["source"] = new JArray(branch.Source.Path), ["transition"] = branch.Ordinal, ["target"] = branch.TargetIndex,
        ["target_id"] = branch.TargetId, ["direction"] = direction
    };

    private static JObject Observe(string kind, Rect bounds, string caption) => new()
    {
        ["kind"] = kind,
        ["values"] = new JObject
        {
            ["origin"] = Point(bounds.X, bounds.Y), ["size"] = new JArray(bounds.Width, bounds.Height), ["caption"] = caption
        }
    };

    private IEnumerable<(string Key, string[] Cells, State? State, Branch[] Branches)> Rows()
    {
        foreach (var state in states)
        {
            var x = state.Axes.Contains("x") ? Plain(Coordinate(state.Raw, "x") ?? Number(state.Origin["x"])) : "";
            var y = state.Axes.Contains("y") ? Plain(Coordinate(state.Raw, "y") ?? Number(state.Origin["y"])) : "";
            yield return (state.Key, [state.Key, Text(state.Title), x, y,
                CultureInfo.InvariantCulture.TextInfo.ToTitleCase(state.Kind), "", ""], state, []);
            var ordinal = 0;
            foreach (var transition in Items(state.Raw, "transition"))
            {
                var key = RowKey(state, ordinal);
                var targets = Targets(transition);
                var branches = targets.Select((id, index) => new Branch(state, ordinal, index, id, transition)).ToArray();
                yield return (key, [key, $"{Text(state.Title)} · {ordinal+1}", "", "", Event(transition),
                    Text((string?)transition["cond"] ?? ""), targets.Length == 0 ? "Stays in source" : Text(string.Join(", ", targets))],
                    null, branches);
                ordinal++;
            }
            var indexInvoke = 0;
            foreach (var invocation in Items(state.Raw, "invoke"))
            {
                var key = $"I-{state.Key}-{++indexInvoke:000}";
                yield return (key, [key, Text(state.Title), "", "", "Invoke", "", Invoke(invocation)], null, []);
            }
        }
    }

    private void Tabular()
    {
        var elements = Rows().ToArray();
        var pages = Metadata(document, Table, new JObject { ["version"] = 1, ["tables"] = new JObject() })["tables"] as JObject
            ?? throw Error("invalid-layout", "Expected table layout inventory.");
        var branches = new List<(Sheet Sheet, string Row, Branch Branch)>();
        for (var offset = 0; offset < Math.Max(1, elements.Length); offset += 12)
        {
            var key = $"T-{tables.Count + 1:000}";
            var sheet = new Sheet(key, "TABULAR", $"{title} · Transition table {tables.Count + 1}");
            tables.Add(sheet);
            var rows = new Dictionary<string, string[]>(StringComparer.Ordinal) { ["ID"] = Header };
            var cells = new JArray();
            var captions = new JObject();
            foreach (var row in elements.Skip(offset).Take(12))
            {
                rows.Add(row.Key, row.Cells);
                branches.AddRange(row.Branches.Select(branch => (sheet, row.Key, branch)));
                if (row.State is not State state)
                    continue;
                state.Tabular = sheet;
                foreach (var axis in state.Axes)
                {
                    var index = axis == "x" ? 2 : 3;
                    cells.Add(new JObject { ["row"] = row.Key, ["column"] = index, ["axis"] = axis,
                        ["state"] = new JArray(state.Path), ["baseline"] = row.Cells[index] });
                }
            }
            var coordinateCells = cells.Select(cell => ((string?)cell["row"], (int)cell["column"]!)).ToHashSet();
            foreach (var (rowId, row) in rows)
            {
                var record = new JObject();
                for (var i = 1; i < row.Length; i++)
                    if (!coordinateCells.Contains((rowId, i)))
                        record.Add(i.ToString(CultureInfo.InvariantCulture), row[i]);
                captions.Add(rowId, record);
            }
            var values = new JObject
            {
                ["origin"] = Point(0, 0), ["column_widths"] = new JArray(Widths), ["row_order"] = new JArray(rows.Keys),
                ["row_heights"] = new JObject(rows.Keys.Select(row => new JProperty(row, row == "ID" ? 34 : 44)))
            };
            if (pages[key] is JObject saved)
            {
                var candidate = (JObject)values.DeepClone();
                foreach (var property in saved.Properties())
                    if (candidate.ContainsKey(property.Name))
                        candidate[property.Name] = property.Value.DeepClone();
                try
                {
                    var widths = Array(candidate["column_widths"], "column widths").Select(Number).ToArray();
                    var heights = Object(candidate["row_heights"], "row heights");
                    var order = Array(candidate["row_order"], "row order").Select(item => String(item, "row ID")).ToArray();
                    Number(candidate["origin"]?["x"]);
                    Number(candidate["origin"]?["y"]);
                    if (widths.Length != Widths.Length || widths.Any(width => width <= 0) ||
                        order.Length != rows.Count || !rows.Keys.ToHashSet().SetEquals(order) ||
                        !rows.Keys.ToHashSet().SetEquals(heights.Properties().Select(property => property.Name)) ||
                        heights.Properties().Any(property => Number(property.Value) <= 0))
                        throw Error("invalid-layout", "Saved table layout does not match the rendered rows and columns.");
                    values = candidate;
                }
                catch (InvalidDataException error)
                {
                    Diagnostics.Add($"{key}: {error.Message}");
                }
            }
            var bounds = new Rect(Number(values["origin"]?["x"]), Number(values["origin"]?["y"]),
                values["column_widths"]!.Select(Number).Sum(), ((JObject)values["row_heights"]!).Properties().Sum(p => Number(p.Value)));
            var observation = new JObject { ["kind"] = "table", ["values"] = values, ["coordinate_cells"] = cells, ["captions"] = captions };
            sheet.Marks.Add(new Mark($"GRID-{key}", "TABLE", new JObject { ["table"] = key }, observation, bounds, "table", Rows: rows));
        }
        foreach (var (sheet, row, branch) in branches)
        {
            var state = Target(branch);
            if (state?.Tabular is Sheet dest && dest != sheet)
                Pair(sheet, dest, branch, state, null, null, row);
        }
    }

    private void Bubble()
    {
        foreach (var state in states)
        {
            var x = Number(state.Origin["x"]);
            var y = Number(state.Origin["y"]);
            var ordinal = 0;
            foreach (var transition in Items(state.Raw, "transition"))
            {
                var targets = Targets(transition);
                if (targets.Length == 0)
                    Caption(state.Bubble, $"STAY-{state.Key}-{ordinal}",
                        new JObject { ["state"] = new JArray(state.Path), ["transition"] = ordinal },
                        $"{Event(transition)} · stays", Point(x, y+StateHeight+ordinal*18));
                else
                {
                    var drawing = Metadata(transition, Drawing, new JObject { ["version"] = 1, ["branches"] = new JArray() });
                    foreach (var (id, index) in targets.Select((target, index) => (target, index)))
                    {
                        var branch = new Branch(state, ordinal, index, id, transition);
                        var target = Target(branch);
                        if (target is null)
                            continue;
                        var authored = Items(drawing, "branches").Where(item => (string?)item["target"] == id).ToArray();
                        if (authored.Length > 1)
                            throw Error("invalid-layout", "Duplicate authored drawing branch.");
                        DrawBranch(branch, target, authored.FirstOrDefault(), targets.Count(value => value == id) == 1);
                    }
                }
                ordinal++;
            }
            var invoke = 0;
            foreach (var invocation in Items(state.Raw, "invoke"))
                Caption(state.Bubble, $"INVOKE-{state.Key}-{++invoke}",
                    new JObject { ["state"] = new JArray(state.Path), ["invoke"] = invoke },
                    "Invoke · " + Invoke(invocation), Point(x, y+StateHeight+19+20*invoke));
        }
        foreach (var state in states)
        {
            var bounds = new Rect(Number(state.Origin["x"]), Number(state.Origin["y"]), StateWidth, StateHeight);
            var caption = Text(state.Path[^1]);
            var observation = Observe("state", bounds, caption);
            observation["values"]!["axes"] = new JArray(state.Axes);
            state.Bubble.Marks.Add(new Mark(state.Key, "STATE", new JObject { ["state"] = new JArray(state.Path) },
                observation, bounds, state.Kind, caption, state.Detail));
        }
    }

    private static void Caption(Sheet sheet, string key, JObject host, string text, JObject position, JObject? seed = null)
    {
        var bounds = new Rect(Number(position["x"]), Number(position["y"]), 220, 22);
        var observation = Observe(seed is null ? "caption" : "label", bounds, text);
        if (seed is not null)
            observation["seed"] = seed;
        sheet.Marks.Add(new Mark(key, "LABEL", host, observation, bounds, "text", text));
    }

    private static JObject Straight((double X, double Y) start, (double X, double Y) end) => new()
    {
        ["start"] = Point(start.X, start.Y),
        ["segments"] = new JArray(new JObject { ["kind"] = "line", ["end"] = Point(end.X, end.Y) }),
        ["from"] = "free", ["to"] = "free"
    };

    private static JObject Loop(double x, double y) => new()
    {
        ["start"] = Point(x+132, y),
        ["segments"] = new JArray(new JObject
        {
            ["kind"] = "cubic", ["first"] = Point(x+184, y-86),
            ["second"] = Point(x+20, y-86), ["end"] = Point(x+72, y)
        }),
        ["from"] = "free", ["to"] = "free"
    };

    private static JToken OwnerToken(State state) =>
        state.Owner is string owner ? new JValue(owner) : JValue.CreateNull();

    private void DrawBranch(Branch branch, State target, JObject? authored, bool editable)
    {
        var source = branch.Source;
        var x = Number(source.Origin["x"]); var y = Number(source.Origin["y"]);
        var tx = Number(target.Origin["x"]); var ty = Number(target.Origin["y"]);
        var label = Event(branch.Transition);
        if (!string.IsNullOrEmpty((string?)branch.Transition["cond"]))
            label += " [" + Text((string)branch.Transition["cond"]!) + "]";
        if (source.Bubble == target.Bubble)
        {
            var sheets = new JObject { ["local"] = OwnerToken(source) };
            var vertical = Math.Abs(tx-x) <= Math.Abs(ty-y);
            var path = source == target ? Loop(x, y) : vertical
                ? Straight((x+StateWidth/2, y+(ty>y ? StateHeight : 0)), (tx+StateWidth/2, ty+(ty>y ? 0 : StateHeight)))
                : Straight((x+(tx>x ? StateWidth : 0), y+StateHeight/2), (tx+(tx>x ? 0 : StateWidth), ty+StateHeight/2));
            DrawPart(source.Bubble, branch, "local", sheets, authored?["local"] as JObject, path, label, editable);
            return;
        }
        var split = new JObject { ["outgoing"] = OwnerToken(source), ["incoming"] = OwnerToken(target) };
        var (output, input) = Pair(source.Bubble, target.Bubble, branch, target, authored, split, editable: editable);
        DrawPart(source.Bubble, branch, "outgoing", split, authored?["outgoing"] as JObject,
            Straight((x+StateWidth, y+32), output), label, editable);
        DrawPart(target.Bubble, branch, "incoming", split, authored?["incoming"] as JObject,
            Straight(input, (tx, ty+32)), "", editable);
    }

    private static RouteCommand[] Commands(JObject path)
    {
        var commands = new List<RouteCommand>();
        void Add(string operation, JObject owner, params string[] names) =>
            commands.Add(new RouteCommand(operation, names.Select(name =>
                (name, Number(owner[name]?["x"]), Number(owner[name]?["y"]))).ToArray()));
        Add("moveTo", path, "start");
        foreach (var segment in Items(path, "segments"))
        {
            if ((string?)segment["kind"] == "line")
                Add("lnTo", segment, "end");
            else if ((string?)segment["kind"] == "cubic")
                Add("cubicBezTo", segment, "first", "second", "end");
            else
                throw Error("invalid-layout", "Only line and cubic path segments are supported.");
        }
        return commands.Count > 1 ? commands.ToArray() : throw Error("invalid-layout", "A route needs a segment.");
    }

    private void DrawPart(Sheet sheet, Branch branch, string direction, JObject sheets, JObject? authored,
        JObject fallback, string label, bool editable)
    {
        var path = authored?["path"] as JObject ?? fallback;
        RouteCommand[] commands;
        try
        {
            if (authored is not null && !JToken.DeepEquals(authored["sheet"], sheets[direction]))
                throw Error("invalid-layout", "The authored drawing uses another sheet.");
            commands = Commands(path);
        }
        catch (InvalidDataException error)
        {
            Diagnostics.Add($"{branch.Source.Title}, transition {branch.Ordinal+1}: {error.Message}");
            path = fallback;
            commands = Commands(fallback);
            editable = false;
        }
        var points = commands.SelectMany(command => command.Points).ToArray();
        var x = points.Min(point => point.X); var y = points.Min(point => point.Y);
        var xMax = points.Max(point => point.X); var yMax = points.Max(point => point.Y);
        var bounds = new Rect(x, y, Math.Max(xMax-x, 1), Math.Max(yMax-y, 1));
        var values = new JObject();
        for (var i = 0; i < commands.Length; i++)
        {
            foreach (var (name, px, py) in commands[i].Points)
            {
                var prefix = i == 0 ? name : $"{i-1}.{name}";
                values[$"{prefix}.x"] = px;
                values[$"{prefix}.y"] = py;
            }
        }
        var key = $"{sheet.Key}-{branch.Source.Key}-{branch.Ordinal}-{branch.TargetIndex}-{direction.ToUpperInvariant()}";
        var observation = editable ? new JObject { ["kind"] = "route",
            ["values"] = new JObject { ["commands"] = new JArray(commands.Select(command => command.Operation)), ["points"] = values },
            ["seed"] = new JObject { ["sheets"] = sheets.DeepClone(), ["geometry"] = path.DeepClone() } } : new JObject();
        sheet.Marks.Insert(0, new Mark($"ROUTE-{key}", "ROUTE", Host(branch, direction), observation, bounds, "route", Commands: commands));
        if (label.Length == 0)
            return;
        var position = authored?["label"] as JObject ?? Point((x+xMax)/2-45, y-24);
        Caption(sheet, $"LABEL-{key}", Host(branch, direction), label, position,
            editable && direction == "outgoing" ? new JObject { ["sheets"] = sheets.DeepClone(), ["geometry"] = position.DeepClone() } : null);
    }

    private ((double X, double Y) Output, (double X, double Y) Input) Pair(
        Sheet source, Sheet dest, Branch branch, State target, JObject? authored, JObject? sheets, string? row = null, bool editable = false)
    {
        var key = $"PAIR-{(row is null ? "B" : "T")}-{branch.Source.Key}-{branch.Ordinal}-{branch.TargetIndex}";
        var output = $"OUT-{key}"; var input = $"IN-{key}";
        Pairs.Add(key, new JArray(output, input));
        (double X, double Y) Tag(Sheet sheet, Sheet peer, string role, string direction, string id, string caption)
        {
            var count = sheet.TagCounts.GetValueOrDefault(direction);
            sheet.TagCounts[direction] = count+1;
            var incoming = direction == "incoming";
            var lane = count / 16;
            var slot = count % 16;
            double width = TagWidth, height = TagHeight, rotation = 0, x, y;
            if (row is not null)
            {
                var table = sheet.Marks[0].Bounds;
                x = table.X+table.Width+20+(2*lane+(incoming ? 1 : 0))*(width+8);
                y = table.Y+slot*(height+5);
                caption = row + " · " + caption;
            }
            else
            {
                x = incoming ? -lane*(width+8) : FrameWidth-width+lane*(width+8);
                y = 20+slot*(height+6);
            }
            if (sheets is not null && authored?[direction] is JObject half && half["tag"] is JObject tag &&
                JToken.DeepEquals(half["sheet"], sheets[direction]))
            {
                x = Number(tag["origin"]?["x"]); y = Number(tag["origin"]?["y"]);
                width = Number(tag["width"]); height = Number(tag["height"]); rotation = Number(tag["rotation"]);
                if (width <= 0 || height <= 0 || rotation < 0 || rotation >= 360)
                    throw Error("invalid-layout", "Invalid tag dimensions or rotation.");
            }
            var bounds = new Rect(x, y, width, height);
            var observation = Observe(editable ? "tag" : "caption", bounds, Text(caption));
            observation["values"]!["rotation"] = rotation;
            if (editable)
                observation["seed"] = new JObject { ["sheets"] = sheets?.DeepClone(), ["geometry"] =
                    new JObject { ["origin"] = Point(x, y), ["width"] = width, ["height"] = height, ["rotation"] = rotation } };
            sheet.Marks.Add(new Mark(id, role, Host(branch, direction), observation, bounds, "tag", Text(caption), peer, key));
            var angle = rotation*Math.PI/180;
            var radius = width/2*(incoming ? 1 : -1);
            return (x+width/2+radius*Math.Cos(angle), y+height/2+radius*Math.Sin(angle));
        }
        return (Tag(source, dest, "OUTPUT", "outgoing", output, $"To {target.Path[^1]}"),
            Tag(dest, source, "INPUT", "incoming", input, $"From {branch.Source.Path[^1]}"));
    }
}
