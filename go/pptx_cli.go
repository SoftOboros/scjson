package main

import (
	"errors"
	"flag"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"strconv"
	"strings"

	"scjson/pptx"

	cli "github.com/urfave/cli/v2"
)

var pptxCommand = &cli.Command{
	Name:            "pptx",
	Usage:           "Import and export portable PowerPoint state charts (export or import)",
	SkipFlagParsing: true,
	Action:          func(c *cli.Context) error { return runPowerPoint(c.Args().Slice()) },
}

type pptxValues []string

func (v *pptxValues) String() string         { return strings.Join(*v, ", ") }
func (v *pptxValues) Set(value string) error { *v = append(*v, value); return nil }

func runPowerPoint(args []string) error {
	const usage = "Usage: scjson pptx export INPUT --view tabular|bubble|both -o OUT\n       scjson pptx import INPUT -o OUT --review REVIEW"
	if len(args) == 0 || args[0] == "help" || args[0] == "--help" || args[0] == "-h" {
		fmt.Println(usage)
		return nil
	}
	switch args[0] {
	case "export":
		return pptxExport(args[1:])
	case "import":
		return pptxImport(args[1:])
	default:
		return fmt.Errorf("%s\nunknown PowerPoint command %q", usage, args[0])
	}
}
func defineOutput(flags *flag.FlagSet, name string) *string {
	path := new(string)
	flags.StringVar(path, "o", "", name)
	flags.StringVar(path, "output", "", name)
	return path
}
func parsePptxFlags(flags *flag.FlagSet, args []string) (string, error) {
	input := ""
	// The existing converter CLI accepts the normal INPUT-then-options ordering.
	if len(args) > 0 && !strings.HasPrefix(args[0], "-") {
		input, args = args[0], args[1:]
	}
	if err := flags.Parse(args); err != nil {
		return "", err
	}
	if input == "" && flags.NArg() == 1 {
		return flags.Arg(0), nil
	}
	if input != "" && flags.NArg() == 0 {
		return input, nil
	}
	return "", fmt.Errorf("a single input path is required")
}
func boundedRead(path string, limit int64) ([]byte, error) {
	if path == "" {
		return nil, nil
	}
	file, err := os.Open(path)
	if err != nil {
		return nil, err
	}
	defer file.Close()
	stat, err := file.Stat()
	if err != nil {
		return nil, err
	}
	if !stat.Mode().IsRegular() || stat.Size() > limit {
		return nil, fmt.Errorf("%s: invalid input file size or type", path)
	}
	data, err := io.ReadAll(io.LimitReader(file, limit+1))
	if err != nil {
		return nil, err
	}
	if int64(len(data)) > limit {
		return nil, fmt.Errorf("%s: input exceeds the size limit", path)
	}
	return data, nil
}
func absolute(path string) (string, os.FileInfo, error) {
	full, err := filepath.Abs(path)
	if err != nil {
		return "", nil, err
	}
	info, err := os.Stat(full)
	if err != nil && !errors.Is(err, os.ErrNotExist) {
		return "", nil, err
	}
	if canonical, err := filepath.EvalSymlinks(full); err == nil {
		full = canonical
	} else {
		if parent, err := filepath.EvalSymlinks(filepath.Dir(full)); err == nil {
			full = filepath.Join(parent, filepath.Base(full))
		}
	}
	return full, info, nil
}
func distinctPaths(paths ...string) error {
	names := map[string]bool{}
	var files []os.FileInfo
	for _, path := range paths {
		if path == "" {
			continue
		}
		name, info, err := absolute(path)
		if err != nil {
			return err
		}
		if names[name] {
			return fmt.Errorf("input and output paths must be distinct")
		}
		names[name] = true
		if info != nil {
			for _, prior := range files {
				if os.SameFile(info, prior) {
					return fmt.Errorf("input and output paths must be distinct")
				}
			}
			files = append(files, info)
		}
	}
	return nil
}
func writePptx(path string, data []byte) error {
	if path == "" {
		return nil
	}
	file, err := os.CreateTemp(filepath.Dir(path), ".scjson-pptx-*")
	if err != nil {
		return err
	}
	defer os.Remove(file.Name())
	if _, err = file.Write(data); err != nil {
		_ = file.Close()
		return err
	}
	if err = file.Close(); err != nil {
		return err
	}
	return os.Rename(file.Name(), path)
}
func pptxExport(args []string) error {
	flags := flag.NewFlagSet("pptx export", flag.ContinueOnError)
	view := flags.String("view", "both", "Presentation view, tabular, bubble, or both")
	out := defineOutput(flags, "Output presentation")
	baseline := flags.String("baseline-out", "", "Exact matching baseline for copied slide fragments")
	source, err := parsePptxFlags(flags, args)
	if errors.Is(err, flag.ErrHelp) {
		return nil
	}
	if err != nil {
		return err
	}
	if *out == "" {
		return fmt.Errorf("choose --output")
	}
	if err = distinctPaths(source, *out, *baseline); err != nil {
		return err
	}
	data, err := boundedRead(source, pptx.MaxExpanded)
	if err != nil {
		return err
	}
	deck, manifest, diagnostics, err := pptx.Export(data, *view)
	if err != nil {
		return err
	}
	if err = writePptx(*out, deck); err != nil {
		return err
	}
	if err = writePptx(*baseline, manifest); err != nil {
		return err
	}
	for _, issue := range diagnostics {
		fmt.Fprintln(os.Stderr, issue)
	}
	return nil
}
func pptxImport(args []string) error {
	flags := flag.NewFlagSet("pptx import", flag.ContinueOnError)
	out := defineOutput(flags, "Recovered chart")
	review := flags.String("review", "", "Layout review JSON")
	baseline := flags.String("baseline", "", "Exact matching baseline from export")
	current := flags.String("current", "", "Current SCJSON chart for fragment or stale comparison")
	acceptAll := flags.Bool("accept-all", false, "Apply all eligible layout changes")
	var accepts, selected pptxValues
	flags.Var(&accepts, "accept", "Apply one numbered layout change")
	flags.Var(&selected, "select", "Review one named pasted object, including each sheet frame")
	source, err := parsePptxFlags(flags, args)
	if errors.Is(err, flag.ErrHelp) {
		return nil
	}
	if err != nil {
		return err
	}
	if *out == "" && *review == "" {
		return fmt.Errorf("choose --output or --review")
	}
	if *out == "" && (*acceptAll || len(accepts) > 0) {
		return fmt.Errorf("accepting changes requires --output")
	}
	if len(accepts) > 0 && *acceptAll {
		return fmt.Errorf("choose --accept or --accept-all")
	}
	if err = distinctPaths(source, *out, *review, *baseline, *current); err != nil {
		return err
	}
	deck, err := boundedRead(source, pptx.MaxFile)
	if err != nil {
		return err
	}
	options := pptx.ImportOptions{Selected: selected, AcceptAll: *acceptAll}
	options.Baseline, err = boundedRead(*baseline, pptx.MaxExpanded)
	if err != nil {
		return err
	}
	options.Current, err = boundedRead(*current, pptx.MaxExpanded)
	if err != nil {
		return err
	}
	for _, raw := range accepts {
		id, err := strconv.Atoi(raw)
		if err != nil || id <= 0 {
			return fmt.Errorf("invalid layout change ID %q", raw)
		}
		options.Accept = append(options.Accept, id)
	}
	chart, report, diagnostics, err := pptx.Import(deck, options)
	if err != nil {
		return err
	}
	if err = writePptx(*review, report); err != nil {
		return err
	}
	if err = writePptx(*out, chart); err != nil {
		return err
	}
	for _, issue := range diagnostics {
		fmt.Fprintln(os.Stderr, issue)
	}
	return nil
}
