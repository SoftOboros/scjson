/*
Agent Name: converter-order
Part of the scjson project.
Developed by Softoboros Technology Inc.
Licensed under the BSD 1-Clause License.
*/
using Entry = System.Collections.Generic.KeyValuePair<string, object?>;

namespace ScjsonCli;

/// <summary>Resolve direct children within a single SCXML owner.</summary>
internal static class ChildOrder
{
    internal static readonly string[] Fields = ["state_order", "region_order", "execution_order"];

    internal static string Field(string owner) => owner switch
    {
        "scxml" or "state" => "state_order",
        "parallel" => "region_order",
        "onentry" or "onexit" or "transition" or "if" or "foreach" or "finalize" => "execution_order",
        _ => ""
    };

    internal static string[] Kinds(string field) => field switch
    {
        "state_order" => ["state", "parallel", "final"],
        "region_order" => ["state", "parallel"],
        "execution_order" => ["raise", "if", "foreach", "send", "script", "assign", "log",
                              "cancel", "elseif", "else", "other_element"],
        _ => []
    };

    internal static bool Keep(Dictionary<string, object?> map, string key) =>
        Fields.Any(f => map.ContainsKey(f) && Kinds(f).Contains(Converter.ResolveChildName(key)));

    internal static void CheckMarker(string owner, string kind, bool afterElse)
    {
        if (kind is "else" or "elseif" && (owner != "if" || afterElse))
            throw new InvalidOperationException($"Invalid {kind} on {owner}");
    }

    private static string Extension(Dictionary<string, object?> payload)
    {
        if (payload.GetValueOrDefault("qname") is not string name || name.Length == 0
            || name.StartsWith("{http://www.w3.org/2005/07/scxml}", StringComparison.Ordinal))
            throw new InvalidOperationException("Invalid extension name");
        return name.StartsWith('{') ? name : "{}" + name;
    }

    internal static IEnumerable<Entry> Entries(string owner, Dictionary<string, object?> map)
    {
        string field = Field(owner);
        foreach (var key in Fields)
            if (map.ContainsKey(key) && key != field)
                throw new InvalidOperationException($"{key} on {owner}");
        if (map.ContainsKey("elseif") || map.ContainsKey("else_value"))
            CheckMarker(owner, "else", false);
        if (map.GetValueOrDefault("else_value") is List<object?> { Count: > 1 })
            throw new InvalidOperationException("Multiple else markers");

        bool supplied = map.TryGetValue(field, out var raw);
        if (field == "" || (!supplied && field == "execution_order")) return map;

        var result = new List<Entry>();
        var queues = new Dictionary<string, Queue<Entry>>();
        var kinds = Kinds(field);
        int? insertion = null;
        foreach (var entry in map)
        {
            if (entry.Key == field) continue;
            string kind = Converter.ResolveChildName(entry.Key);
            if (!kinds.Contains(kind))
            {
                result.Add(entry);
                continue;
            }
            insertion ??= result.Count;
            if (entry.Value == null) continue;
            foreach (var item in entry.Value as List<object?> ?? [entry.Value])
            {
                if (item is not Dictionary<string, object?> payload)
                    throw new InvalidOperationException($"Expected object for {entry.Key}");
                string token = kind == "other_element" ? Extension(payload) : kind;
                if (!queues.TryGetValue(token, out var queue)) queues[token] = queue = new();
                queue.Enqueue(new Entry(entry.Key, payload));
            }
        }

        var ordered = new List<Entry>();
        if (supplied)
        {
            if (raw is not List<object?> order)
                throw new InvalidOperationException($"Expected array for {field}");
            bool afterElse = false;
            foreach (var token in order)
            {
                if (token is not string kind || !queues.TryGetValue(kind, out var queue) || queue.Count == 0)
                    throw new InvalidOperationException($"Unknown or excess child in {field}");
                CheckMarker(owner, kind, afterElse);
                afterElse |= kind == "else";
                ordered.Add(queue.Dequeue());
            }
            if (queues.Values.Any(q => q.Count > 0))
                throw new InvalidOperationException($"Missing child in {field}");
        }
        else
        {
            foreach (var kind in kinds)
                if (queues.TryGetValue(kind, out var queue)) ordered.AddRange(queue);
        }
        result.InsertRange(insertion ?? result.Count, ordered);
        return result;
    }
}
