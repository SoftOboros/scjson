/*
Agent Name: converter-documentation
Part of the scjson project.
Developed by Softoboros Technology Inc.
Licensed under the BSD 1-Clause License.
*/
using System.Xml.Linq;

namespace ScjsonCli;

/// <summary>Keep authoring comments separate from executable children and XML attributes.</summary>
internal static class Documentation
{
    private static string Repair(string body)
    {
        if (!body.Contains('\n')) return body.Trim();
        var lines = body.Split('\n').SkipWhile(string.IsNullOrWhiteSpace).ToList();
        while (lines.Count > 0 && string.IsNullOrWhiteSpace(lines[^1])) lines.RemoveAt(lines.Count - 1);
        if (lines.Count == 0) return "";
        int indent = lines.Where(s => !string.IsNullOrWhiteSpace(s)).Min(s => s.Length - s.TrimStart(' ', '\t').Length);
        return string.Join("\n", lines.Select(s => s.Length >= indent ? s[indent..] : s));
    }

    internal static List<string> Comments(IEnumerable<XComment> comments) =>
        comments.Select(c => Repair(c.Value)).Where(s => s.Length > 0).ToList();

    internal static void Flush(List<string> pending, Dictionary<string, object?> owner)
    {
        if (pending.Count == 0) return;
        var entries = new List<string>(pending);
        if (owner.GetValueOrDefault("help_text") is List<string> trailing) entries.AddRange(trailing);
        owner["help_text"] = entries;
        pending.Clear();
    }

    internal static void Annotate(XElement element, object? value)
    {
        if (value is not List<object?> entries || entries.Any(e => e is not string))
            throw new InvalidOperationException("help_text must be a string array");
        foreach (string text in entries.Cast<string>())
        {
            if (string.IsNullOrWhiteSpace(text)) continue;
            string safe = text;
            while (safe.Contains("--")) safe = safe.Replace("--", "- -");
            element.AddAnnotation(new XComment(safe.EndsWith('-') ? safe + " " : safe));
        }
    }

    internal static void Emit(XDocument document)
    {
        foreach (var element in document.Descendants().ToList())
            foreach (var comment in element.Annotations<XComment>()) element.AddBeforeSelf(comment);
    }
}
