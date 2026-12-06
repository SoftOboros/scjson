/*
Agent Name: cs-pptx-cli

Part of the scjson project.
Developed by Softoboros Technology Inc.
Licensed under the BSD 1-Clause License.
*/

using System.Globalization;
using Newtonsoft.Json;
using static ScjsonCli.PptxPackage;

namespace ScjsonCli;

/// <summary>Exposes portable chart conversion through the scjson command line.</summary>
internal static class PptxCli
{
    private sealed class Options
    {
        internal string? Input { get; set; }
        internal string? Output { get; set; }
        internal string? Review { get; set; }
        internal string? Baseline { get; set; }
        internal string? Current { get; set; }
        internal string View { get; set; } = "both";
        internal List<int> Accept { get; } = [];
        internal List<string> Select { get; } = [];
        internal bool AcceptAll { get; set; }
    }

    internal static int Run(string[] args)
    {
        if (args.Length == 0 || args.Any(value => value is "-h" or "--help"))
        {
            Console.WriteLine("scjson pptx export INPUT [--view tabular|bubble|both] -o OUT [--baseline-out FILE]");
            Console.WriteLine("scjson pptx import INPUT [-o OUT] [--review FILE] [--accept N | --accept-all]");
            Console.WriteLine("                   [--baseline FILE] [--select OBJECT] [--current FILE]");
            return 0;
        }
        try
        {
            var command = args[0];
            if (command is not ("export" or "import"))
                throw Error("invalid-command", command);
            var options = ParseOptions(args,command == "export");
            if (options.Input is null)
                throw Error("missing-input");
            var input = ReadFile(options.Input, MaxFile);
            if (command == "export")
                Export(input,options);
            else
                Import(input,options);
            return 0;
        }
        catch (Exception error)
        {
            Console.Error.WriteLine($"Error: {error.Message}");
            return 1;
        }
    }

    private static Options ParseOptions(string[] args, bool export)
    {
        var result = new Options();
        for (var i=1; i<args.Length; i++)
        {
            var arg = args[i];
            string Value() => ++i<args.Length && args[i].Length>0 ? args[i] : throw Error("missing-option-value",arg);
            switch (arg)
            {
                case "-o" or "--output": result.Output = Value(); break;
                case "--view" when export: result.View = Value(); break;
                case "--baseline-out" when export:
                case "--baseline" when !export: result.Baseline = Value(); break;
                case "--review" when !export: result.Review = Value(); break;
                case "--current" when !export: result.Current = Value(); break;
                case "--select" when !export: result.Select.Add(Value()); break;
                case "--accept-all" when !export: result.AcceptAll = true; break;
                case "--accept" when !export:
                    if (!int.TryParse(Value(),NumberStyles.None,CultureInfo.InvariantCulture,out var accept) || accept < 1)
                        throw Error("invalid-change-index");
                    result.Accept.Add(accept);
                    break;
                default:
                    if (arg.StartsWith('-') || result.Input is not null)
                        throw Error("invalid-argument",arg);
                    result.Input = arg;
                    break;
            }
        }
        return result;
    }

    private static void Distinct(IEnumerable<string?> sources, params string?[] destinations)
    {
        var paths = new HashSet<string>(sources.OfType<string>().Select(Path.GetFullPath),
            OperatingSystem.IsWindows() ? StringComparer.OrdinalIgnoreCase : StringComparer.Ordinal);
        foreach (var destination in destinations.OfType<string>())
            if (!paths.Add(Path.GetFullPath(destination)))
                throw Error("duplicate-path", "Input and output paths must be distinct.");
    }

    private static void Write(string file, byte[] data)
    {
        var path = Path.GetFullPath(file);
        var folder = Path.GetDirectoryName(path)!;
        var scratch = Path.Combine(folder, $".scjson-{Guid.NewGuid():N}.tmp");
        try
        {
            using (var output = new FileStream(scratch,FileMode.CreateNew,FileAccess.Write,FileShare.None))
                output.Write(data);
            File.Move(scratch,path,true);
        }
        finally
        {
            if (File.Exists(scratch))
                File.Delete(scratch);
        }
    }

    private static void Export(byte[] input, Options options)
    {
        if (options.Output is null)
            throw Error("missing-output");
        Distinct([options.Input],options.Output,options.Baseline);
        var result = PptxWriter.Write(input,options.View);
        Write(options.Output,result.Data);
        if (options.Baseline is not null)
            Write(options.Baseline,result.Baseline);
        foreach (var diagnostic in result.Diagnostics)
            Console.Error.WriteLine(diagnostic);
    }

    private static void Import(byte[] input, Options options)
    {
        if (options.Output is null && options.Review is null)
            throw Error("missing-output", "Choose --output or --review.");
        if (options.Output is null && (options.AcceptAll || options.Accept.Count != 0))
            throw Error("missing-output", "Accepting edits requires --output.");
        if (options.AcceptAll && options.Accept.Count > 0)
            throw Error("invalid-select", "Choose --accept or --accept-all.");
        Distinct([options.Input,options.Current,options.Baseline],options.Output,options.Review);
        var supplied = options.Baseline is null ? null : new Baseline(ReadFile(options.Baseline,MaxExpanded));
        var admitted = Inspect(input,supplied,options.Select);
        if (admitted.Baseline.Roots.Length != 1)
            throw Error("invalid-baseline", "The CLI requires a single root chart.");
        if (!admitted.Attached && options.Current is null)
            throw Error("fragment-current-required");
        var root = admitted.Baseline.Roots[0];
        if (admitted.Bindings.Values.Any(binding => (string?)binding.Descriptor["chart"] != root))
            throw Error("invalid-baseline", "The CLI requires root chart object bindings.");
        var original = admitted.Baseline.Charts[root];
        var current = options.Current is null ? original : ReadFile(options.Current,MaxExpanded);
        var saved = Parse(original);
        var review = PptxReview.Read(admitted,saved,options.Current is null ? saved : Parse(current));
        if (options.Accept.Any(id => id>review.Changes.Count))
            throw Error("invalid-change-index", "The selected change is absent from this review.");
        var selected = options.AcceptAll ? Enumerable.Range(1,review.Changes.Count).ToArray() : options.Accept.ToArray();
        if (options.Review is not null)
            Write(options.Review,JsonBytes(review.Report(admitted)));
        if (options.Output is not null)
            Write(options.Output,selected.Length == 0 ? current : JsonBytes(review.Apply(selected)));
        foreach (var diagnostic in review.Diagnostics)
            Console.Error.WriteLine(diagnostic);
        if (review.Changes.Count>0 && selected.Length == 0 && options.Review is null)
            Console.Error.WriteLine($"{review.Changes.Count} proposed layout edits. Use --review to inspect them.");
    }
}
