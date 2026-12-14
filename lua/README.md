<p align="center"><img src="https://raw.githubusercontent.com/SoftOboros/scjson/main/scjson.png" alt="scjson logo" width="200"/></p>

# Lua SCJSON

This directory provides a Lua-based implementation of the SCXML ↔ scjson utility.

## Development Setup

1. Install Lua and Luarocks using apt:

```bash
sudo apt-get update
sudo apt-get install -y lua5.4 luarocks
```

2. Install required Lua modules:

```bash
luarocks install luaexpat --deps-mode=one
luarocks install dkjson --deps-mode=one
luarocks install busted --deps-mode=one
```

> If you are behind a proxy, configure Luarocks with the appropriate proxy settings.

3. Run tests:

```bash
busted -v tests
```

The provided `scjson.lua` module offers minimal conversion utilities. It is intended as a starting point for a complete Lua port of the reference Python implementation.

## PowerPoint interchange

The PowerPoint commands also require lua-zlib and luaossl. On Ubuntu 24.04,
install the `lua-zlib` and `lua-luaossl` packages. The other commands load
neither module.

```sh
lua bin/scjson pptx export chart.scjson --view both -o chart.pptx
lua bin/scjson pptx import chart.pptx -o chart.scjson --review chart-layout.json
```

Use `--view tabular` or `--view bubble` to export a single view. Use
`--accept INDEX` or `--accept-all` to apply proposed layout changes to the
output. A fragment whose baseline did not survive copying requires the
original baseline, the selected object IDs, and a current chart.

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
