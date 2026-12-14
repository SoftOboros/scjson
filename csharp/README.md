<p align="center"><img src="https://raw.githubusercontent.com/SoftOboros/scjson/main/scjson.png" alt="scjson logo" width="200"/></p>

# scjson C# Package

This directory contains the .NET implementation of **scjson**, providing a command line tool and library to convert between `.scxml` and `.scjson` files.

## Installation

```bash
dotnet build csharp/ScjsonCli
```

After building you can run the CLI with:

```bash
dotnet run --project csharp/ScjsonCli -- json path/to/machine.scxml
```

## Command Line Usage

```bash
scjson json path/to/machine.scxml
scjson xml path/to/machine.scjson
scjson validate path/to/dir -r
```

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
