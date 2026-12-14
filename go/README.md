<p align="center"><img src="https://raw.githubusercontent.com/SoftOboros/scjson/main/scjson.png" alt="scjson logo" width="200"/></p>

# scjson Go Package

This directory contains the Go implementation of **scjson**, a format for representing SCXML state machines in JSON. The command line tool can convert between `.scxml` and `.scjson` files and validate documents using the shared schema.

## Installation

```bash
go install github.com/softoboros/scjson/go@latest
```

You can also build from this repository:

```bash
cd go && go build
```

## Command Line Usage

```bash
scjson json path/to/machine.scxml
scjson xml path/to/machine.scjson
scjson validate path/to/dir -r
```

### PowerPoint interchange

Use `tabular`, `bubble`, or `both` to choose the editable slides. Each deck embeds the complete canonical SCJSON and the authored layout for both views. Import previews the edits and can recover the chart directly from the deck.

```bash
scjson pptx export chart.scjson --view both -o chart.pptx
scjson pptx import chart.pptx -o recovered.scjson --review layout.json
scjson pptx import chart.pptx -o updated.scjson --review layout.json --accept 1
```

Use `--accept` with a numbered change from the review, or `--accept-all` to apply every eligible change. Table layout, state positions, sheet tag and label positions, and line and cubic control points can be edited on a sheet with its tagged frame intact. Conflicts and changes to chart-derived captions appear in the review. Importing the unchanged layout recovers the original SCJSON bytes.

To review copied slides that lost the presentation baseline, save it during export with `--baseline-out`. Supply that same file with `--baseline`, supply the current chart with `--current`, and repeat `--select` for each logical object in the copied scope, including each sheet frame.

## Documentation and XInclude

The converter imports authoring comments as ordered `help_text` arrays and emits
one leading comment per entry. It follows the current Python reference for
embedded charts inside `content`, where comment promotion stops. Keep the
original XML if you need those comments or exact lexical placement.

XInclude uses preserve mode. The converter keeps unresolved directives in
`other_element` with expanded names and does not read the referenced files.
Grouping children by kind can change where an include appears among states.
Keep the original XML for assembly that depends on that position.

All source code in this directory is released under the BSD 1-Clause license. See [LICENSE](./LICENSE) and [LEGAL.md](./LEGAL.md) for details.
