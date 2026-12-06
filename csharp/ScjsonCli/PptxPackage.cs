/*
Agent Name: cs-pptx-package

Part of the scjson project.
Developed by Softoboros Technology Inc.
Licensed under the BSD 1-Clause License.
*/

using System.IO.Compression;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using System.Text.RegularExpressions;
using System.Xml;
using System.Xml.Linq;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;

namespace ScjsonCli;

/// <summary>Implements the versioned scjson presentation carrier and native object identities.</summary>
internal static class PptxPackage
{
    internal const int MaxFile = 32 * 1024 * 1024;
    internal const int MaxExpanded = 128 * 1024 * 1024;
    internal const int MaxParts = 4096;
    internal static readonly XNamespace P = "http://schemas.openxmlformats.org/presentationml/2006/main";
    internal static readonly XNamespace A = "http://schemas.openxmlformats.org/drawingml/2006/main";
    internal static readonly XNamespace R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships";
    internal static readonly XNamespace Rel = "http://schemas.openxmlformats.org/package/2006/relationships";
    internal static readonly XNamespace Types = "http://schemas.openxmlformats.org/package/2006/content-types";
    internal static readonly XNamespace BaselineNs = "urn:scjson:pptx:baseline:1";
    internal static readonly XNamespace Ds = "http://schemas.openxmlformats.org/officeDocument/2006/customXml";
    private static readonly string[] TagFields = ["view", "sheet", "role", "pair"];
    private static readonly Regex Identifier = new("^[A-Z0-9][A-Z0-9_./:-]*$", RegexOptions.CultureInvariant);

    internal static string Digest(byte[] value) => Convert.ToHexString(SHA256.HashData(value));
    internal static byte[] JsonBytes(JToken token) => Encoding.UTF8.GetBytes(token.ToString(Newtonsoft.Json.Formatting.None));
    internal static InvalidDataException Error(string code, string? detail = null) =>
        new(string.IsNullOrEmpty(detail) ? code : $"{code}: {detail}");

    internal static JObject Parse(byte[] bytes)
    {
        using var document = JsonDocument.Parse(bytes);
        if (document.RootElement.ValueKind != JsonValueKind.Object)
            throw Error("invalid-baseline", "Expected a JSON object.");
        using var text = new StringReader(Encoding.UTF8.GetString(bytes));
        using var reader = new JsonTextReader(text) { DateParseHandling = DateParseHandling.None, MaxDepth = 64 };
        return JObject.Load(reader, new JsonLoadSettings { DuplicatePropertyNameHandling = DuplicatePropertyNameHandling.Error });
    }

    internal static JObject Object(JToken? value, string label) =>
        value as JObject ?? throw Error("invalid-baseline", $"Expected an object for {label}.");

    internal static JArray Array(JToken? value, string label) =>
        value as JArray ?? throw Error("invalid-baseline", $"Expected an array for {label}.");

    internal static string String(JToken? value, string label) =>
        value?.Type == JTokenType.String ? value.Value<string>()! : throw Error("invalid-baseline", $"Expected text for {label}.");

    internal static string Attr(XElement element, XName name) =>
        (string?)element.Attribute(name) ?? throw Error("invalid-package", $"Missing {name.LocalName}.");

    internal static XElement ReadXml(Stream stream)
    {
        using var reader = XmlReader.Create(stream, new XmlReaderSettings
        {
            DtdProcessing = DtdProcessing.Prohibit,
            XmlResolver = null,
            MaxCharactersInDocument = MaxExpanded
        });
        return XElement.Load(reader);
    }

    internal static byte[] ReadFile(string file, int limit)
    {
        using var input = File.OpenRead(file);
        if (input.Length > limit)
            throw Error("package-size");
        var bytes = new byte[input.Length];
        input.ReadExactly(bytes);
        return bytes;
    }

    internal static string RelationshipPart(string part)
    {
        var separator = part.LastIndexOf('/') + 1;
        return part[..separator] + "_rels/" + part[separator..] + ".rels";
    }

    internal static XElement Relationships() => new(Rel + "Relationships");
    internal static XElement Relationship(string id, string role, string target) =>
        new(Rel + "Relationship", new XAttribute("Id", id), new XAttribute("Type", R.NamespaceName + "/" + role),
            new XAttribute("Target", target));

    internal sealed class Parts : IDisposable
    {
        private readonly ZipArchive zip;
        private readonly Dictionary<string, ZipArchiveEntry> entries = new(StringComparer.Ordinal);

        internal Parts(byte[] data)
        {
            if (data.Length > MaxFile)
                throw Error("package-size");
            zip = new ZipArchive(new MemoryStream(data, false), ZipArchiveMode.Read);
            try
            {
                if (zip.Entries.Count > MaxParts)
                    throw Error("package-parts");
                var names = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
                long total = 0;
                foreach (var entry in zip.Entries)
                {
                    if (!names.Add(entry.FullName) || entry.Length > MaxExpanded - total)
                        throw Error("package-parts");
                    total += entry.Length;
                    entries.Add(entry.FullName, entry);
                }
            }
            catch
            {
                zip.Dispose();
                throw;
            }
        }

        internal XElement Xml(string name)
        {
            if (!entries.TryGetValue(name, out var entry))
                throw Error("missing-part", name);
            using var stream = entry.Open();
            return ReadXml(stream);
        }

        internal Dictionary<string, XElement> Rels(string part)
        {
            var path = RelationshipPart(part);
            var relationships = new Dictionary<string, XElement>(StringComparer.Ordinal);
            if (!entries.ContainsKey(path))
                return relationships;
            var root = Xml(path);
            if (root.Name != Rel + "Relationships")
                throw Error("invalid-relationships", path);
            foreach (var relation in root.Elements(Rel + "Relationship"))
                if (!relationships.TryAdd(Attr(relation, "Id"), relation))
                    throw Error("invalid-relationships", path);
            return relationships;
        }

        internal string Related(string part, Dictionary<string, XElement> relationships, string id, string role)
        {
            if (!relationships.TryGetValue(id, out var relationship) ||
                (string?)relationship.Attribute("Type") != R.NamespaceName + "/" + role ||
                ((string?)relationship.Attribute("TargetMode") ?? "Internal") != "Internal")
                throw Error("invalid-relationship", $"{part}:{id}");
            var target = Attr(relationship, "Target");
            if (target.Contains('?') || target.Contains('#') || target.StartsWith("//", StringComparison.Ordinal) ||
                Regex.IsMatch(target, "^[a-zA-Z][a-zA-Z0-9+.-]*:"))
                throw Error("invalid-relationship-target", target);
            var path = Uri.UnescapeDataString(target);
            if (path.Length == 0 || path.Contains('\\') || path.Any(c => c < 32))
                throw Error("invalid-relationship-target", target);
            var combined = path.StartsWith('/') ? path : part[..(part.LastIndexOf('/') + 1)] + path;
            var segments = new List<string>();
            foreach (var component in combined.Split('/'))
            {
                if (component is "" or ".")
                    continue;
                if (component == "..")
                {
                    if (segments.Count == 0)
                        throw Error("invalid-relationship-target", target);
                    segments.RemoveAt(segments.Count - 1);
                }
                else
                    segments.Add(component);
            }
            var resolved = string.Join('/', segments);
            if (!entries.ContainsKey(resolved))
                throw Error("missing-part", resolved);
            return resolved;
        }

        public void Dispose() => zip.Dispose();
    }

    internal sealed class Baseline
    {
        internal byte[] Payload { get; }
        internal string Hash { get; }
        internal JObject Manifest { get; }
        internal JObject Objects { get; }
        internal JObject Pairs { get; }
        internal string Instance { get; }
        internal string[] Views { get; }
        internal string[] Roots { get; }
        internal string Scope { get; }
        internal Dictionary<string, byte[]> Charts { get; } = new(StringComparer.Ordinal);
        internal HashSet<string> Available { get; }

        internal Baseline(byte[] payload)
        {
            if (payload.Length > MaxExpanded)
                throw Error("baseline-size");
            Payload = payload;
            Hash = Digest(payload);
            Manifest = Parse(payload);
            if (Manifest["version"]?.Type != JTokenType.Integer || (int)Manifest["version"]! != 1)
                throw Error("unsupported-manifest-version");
            Instance = String(Manifest["instance"], "instance");
            if (!Guid.TryParseExact(Instance, "D", out var instance) || instance.ToString("D").ToUpperInvariant() != Instance)
                throw Error("invalid-baseline", "Expected a canonical uppercase instance.");
            Views = Array(Manifest["views"], "views").Select(view => String(view, "view")).ToArray();
            if (Views.Length == 0 || Views.Distinct().Count() != Views.Length ||
                Views.Any(view => view is not ("TABULAR" or "BUBBLE")))
                throw Error("invalid-baseline", "Expected one or both views.");
            Scope = String(Manifest["scope"], "scope");
            if (Scope is not ("complete" or "selected"))
                throw Error("invalid-baseline", "Unknown export scope.");
            foreach (var token in Array(Manifest["charts"], "charts"))
            {
                var chart = Object(token, "chart record");
                var id = String(chart["id"], "chart ID");
                if (String(chart["encoding"], "chart encoding") != "base64")
                    throw Error("unsupported-baseline-encoding");
                var bytes = Base64(String(chart["scjson"], "chart payload"));
                if (Digest(bytes) != String(chart["digest"], "chart digest"))
                    throw Error("chart-digest-mismatch", id);
                if (id.Length == 0 || !Charts.TryAdd(id, bytes))
                    throw Error("invalid-baseline", "Invalid or duplicate chart ID.");
                Parse(bytes);
            }
            Roots = Array(Manifest["roots"], "roots").Select(root => String(root, "root")).ToArray();
            if (Roots.Length == 0 || Roots.Distinct().Count() != Roots.Length || Roots.Any(key => !Charts.ContainsKey(key)))
                throw Error("invalid-baseline", "Invalid root chart IDs.");
            Object(Manifest["positions"], "positions");
            Objects = Object(Manifest["objects"], "objects");
            Pairs = Object(Manifest["pairs"], "pairs");
            var omitted = Array(Manifest["omitted"] ?? new JArray(), "omitted")
                .Select(key => String(key, "omitted key")).ToArray();
            if (Objects.Count == 0 || omitted.Distinct().Count() != omitted.Length ||
                (omitted.Length > 0 && Scope != "selected") || omitted.Any(key => !Objects.ContainsKey(key)))
                throw Error("invalid-baseline", "Invalid object inventory or omitted object set.");
            Available = new HashSet<string>(Objects.Properties().Select(item => item.Name).Except(omitted), StringComparer.Ordinal);
            foreach (var entry in Objects.Properties())
            {
                var item = Object(entry.Value, "object descriptor");
                if (!Identifier.IsMatch(entry.Name) || !Charts.ContainsKey(String(item["chart"], "chart")) ||
                    Object(item["host"], "host").Count == 0 || !Views.Contains(String(item["view"], "view")) ||
                    !Identifier.IsMatch(String(item["sheet"], "sheet")) || !Identifier.IsMatch(String(item["role"], "role")))
                    throw Error("invalid-baseline", $"Invalid object locator {entry.Name}.");
                if (item["pair"] is not null &&
                    (Pairs[String(item["pair"], "pair")] is not JArray members || !members.Values<string>().Contains(entry.Name)))
                    throw Error("invalid-baseline", $"Undeclared pair on {entry.Name}.");
            }
            foreach (var entry in Pairs.Properties())
            {
                var names = Array(entry.Value, "pair members").Select(item => String(item, "member")).ToArray();
                if (!Identifier.IsMatch(entry.Name) || names.Length != 2 || names[0] == names[1])
                    throw Error("invalid-baseline", $"Invalid pair {entry.Name}.");
                var left = Object(Objects[names[0]], "left member");
                var right = Object(Objects[names[1]], "right member");
                if ((string?)left["chart"] != (string?)right["chart"] || (string?)left["view"] != (string?)right["view"] ||
                    (string?)left["sheet"] == (string?)right["sheet"] ||
                    !new HashSet<string?>([(string?)left["role"], (string?)right["role"]]).SetEquals(["INPUT", "OUTPUT"]) ||
                    (string?)left["pair"] != entry.Name || (string?)right["pair"] != entry.Name)
                    throw Error("invalid-baseline", $"Inconsistent pair {entry.Name}.");
            }
        }

        internal Dictionary<string, string> Tags(string key)
        {
            if (Objects[key] is not JObject item)
                throw Error("unknown-object", key);
            var result = new Dictionary<string, string>(StringComparer.Ordinal)
            {
                ["SCJSON_INSTANCE"] = Instance, ["SCJSON_BASELINE"] = Hash, ["SCJSON_OBJECT"] = key
            };
            foreach (var field in TagFields)
                if (item[field] is JToken value)
                    result.Add("SCJSON_" + field.ToUpperInvariant(), String(value, field));
            return result;
        }
    }

    private static byte[] Base64(string text)
    {
        var data = Convert.FromBase64String(text);
        if (Convert.ToBase64String(data) != text)
            throw Error("invalid-baseline", "Expected canonical base64.");
        return data;
    }

    internal sealed record Binding(string Slide, XElement Shape, JObject Descriptor);
    internal sealed record Inspection(Baseline Baseline, bool Attached, string Scope, Dictionary<string, Binding> Bindings);

    internal static Inspection Inspect(byte[] bytes, Baseline? supplied, IReadOnlyCollection<string> selected)
    {
        using var parts = new Parts(bytes);
        var rootRels = parts.Rels("");
        var mainIds = rootRels.Where(pair => (string?)pair.Value.Attribute("Type") == R.NamespaceName + "/officeDocument")
            .Select(pair => pair.Key).ToArray();
        if (mainIds.Length != 1)
            throw Error("missing-presentation");
        var presentation = parts.Related("", rootRels, mainIds[0], "officeDocument");
        var root = parts.Xml(presentation);
        if (root.Name != P + "presentation")
            throw Error("missing-presentation", presentation);
        var relationships = parts.Rels(presentation);
        Baseline? attached = null;
        foreach (var item in root.Element(P + "custDataLst")?.Elements(P + "custData") ?? [])
        {
            var body = parts.Xml(parts.Related(presentation, relationships, Attr(item, R + "id"), "customXml"));
            if (body.Name != BaselineNs + "baseline")
                continue;
            if (attached is not null)
                throw Error("multiple-baselines");
            if ((string?)body.Attribute("version") != "1" || (string?)body.Attribute("encoding") != "base64" || body.HasElements)
                throw Error("unsupported-baseline-version");
            var data = Base64(body.Value);
            if (Digest(data) != (string?)body.Attribute("sha256"))
                throw Error("baseline-digest-mismatch");
            attached = new Baseline(data);
        }
        if (attached is not null && supplied is not null && !attached.Payload.AsSpan().SequenceEqual(supplied.Payload))
            throw Error("baseline-digest-mismatch");
        if (attached is null && (supplied is null || selected.Count == 0))
            throw Error("matching-baseline-required");

        var baseline = (attached ?? supplied)!;
        var bindings = new Dictionary<string, Binding>(StringComparer.Ordinal);
        var sheets = new Dictionary<(string?, string?, string?), string>();
        foreach (var slideRef in root.Element(P + "sldIdLst")?.Elements(P + "sldId") ?? [])
        {
            var part = parts.Related(presentation, relationships, Attr(slideRef, R + "id"), "slide");
            var slide = parts.Xml(part);
            var slideRels = parts.Rels(part);
            foreach (var properties in slide.Descendants(P + "nvPr"))
            {
                var tag = properties.Element(P + "custDataLst")?.Element(P + "tags");
                if (tag is null)
                    continue;
                var tagList = parts.Xml(parts.Related(part, slideRels, Attr(tag, R + "id"), "tags"));
                var entries = tagList.Elements(P + "tag").Select(x => (Name: Attr(x, "name"), Value: Attr(x, "val"))).ToArray();
                var tags = entries.Where(x => x.Name.StartsWith("SCJSON_", StringComparison.Ordinal)).ToArray();
                if (tags.Length == 0)
                    continue;
                if (entries.Select(x => x.Name).Distinct(StringComparer.Ordinal).Count() != entries.Length)
                    throw Error("object-identity-mismatch", "Duplicate native tags.");
                var observed = tags.ToDictionary(x => x.Name, x => x.Value, StringComparer.Ordinal);
                observed.TryGetValue("SCJSON_OBJECT", out var key);
                key ??= "";
                if (observed.GetValueOrDefault("SCJSON_INSTANCE") != baseline.Instance)
                    throw Error("export-instance-mismatch", key);
                if (observed.GetValueOrDefault("SCJSON_BASELINE") != baseline.Hash)
                    throw Error("baseline-digest-mismatch", key);
                if (bindings.ContainsKey(key))
                    throw Error("duplicate-object", key);
                var expected = baseline.Tags(key);
                if (expected.Count != observed.Count || expected.Any(x => observed.GetValueOrDefault(x.Key) != x.Value))
                    throw Error("object-identity-mismatch", key);
                var item = (JObject)baseline.Objects[key]!;
                var sheet = ((string?)item["chart"], (string?)item["view"], (string?)item["sheet"]);
                if (!sheets.TryAdd(sheet, part) && sheets[sheet] != part)
                    throw Error("split-sheet", sheet.Item3);
                var id = (string?)properties.Parent?.Element(P + "cNvPr")?.Attribute("id");
                var shape = properties.Parent?.Parent;
                if (string.IsNullOrEmpty(id) || shape is null)
                    throw Error("missing-shape-id", key);
                if (slide.Descendants(P + "cNvPr").Count(node => (string?)node.Attribute("id") == id) != 1)
                    throw Error("duplicate-object", key);
                bindings.Add(key, new Binding(part, shape, item));
            }
        }
        var requested = selected.Count == 0 ? baseline.Available : selected.ToHashSet(StringComparer.Ordinal);
        if (!requested.IsSubsetOf(baseline.Available) || !requested.SetEquals(bindings.Keys))
            throw Error("requested-scope-mismatch");
        return new Inspection(baseline, attached is not null, selected.Count == 0 ? baseline.Scope : "selected", bindings);
    }

    internal static byte[] Build(IReadOnlyDictionary<string, XElement> parts)
    {
        if (parts.Count > MaxParts)
            throw Error("package-parts");
        using var output = new MemoryStream();
        using (var package = new ZipArchive(output, ZipArchiveMode.Create, leaveOpen: true))
        {
            long expanded = 0;
            foreach (var (path, xml) in parts)
            {
                var data = Encoding.UTF8.GetBytes(xml.ToString(SaveOptions.DisableFormatting));
                expanded += data.Length;
                if (expanded > MaxExpanded)
                    throw Error("package-parts");
                using var part = package.CreateEntry(path, CompressionLevel.Fastest).Open();
                part.Write(data);
            }
        }
        if (output.Length > MaxFile)
            throw Error("package-size");
        return output.ToArray();
    }
}
