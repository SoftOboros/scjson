# Parallel PPTX converter work

The [package](../../../docs/concepts/SCJSON-PPTX-01-CONCEPTS.md) and [layout](../../../docs/concepts/SCJSON-PPTX-02-CONCEPTS.md) contracts govern every lane. Use the [language qualification matrix](../../../docs/concepts/SCJSON-PPTX-03-CONCEPTS.md#3-language-qualification) for acceptance. The orchestrator owns the Python reference, shared fixtures, exchange runner, and qualification receipts.

## Language lanes

Use one native scjson worktree per implementation agent. Start from the same scjson base revision. The independent worktrees contain that base and use the primary checkout for the working Python reference, contracts, and shared corpus. Keep production changes, dependencies, and tests within the assigned language directory.

Before dispatching a lane, verify that `git rev-parse --show-toplevel` resolves to its checkout and that its working tree is clean. In a submodule with a shared `core.worktree` setting, set the lane root in worktree-local Git configuration and verify it again.

| Lane | Owns | Start here |
| --- | --- | --- |
| JavaScript / TypeScript | `js/` | `npm --prefix js ci`, `npm --prefix js run build`, and `npm --prefix js test -- --runInBand`. The CLI is `node js/bin/scjson.js`. The checkout needs the lockfile dependencies. |
| Rust | `rust/` | `cargo metadata --offline --locked` passed. Build and test with `cargo build --locked` and `cargo test --locked`. The CLI artifact is `rust/target/debug/scjson_rust` with the platform suffix. |
| C# | `csharp/` | Use the .NET 8 SDK to build `csharp/ScjsonCli/ScjsonCli.csproj` and test `csharp/Scjson.Tests/Scjson.Tests.csproj`. Verify exact NuGet restore before reporting a build. Invoke the built `ScjsonCli.dll` with the .NET 8 host. |
| Go | `go/` | Provision the module's Go toolchain. Use `go build -o scjson .` and `go test ./...` from `go/`. |
| Swift | `swift/` | Provision SwiftPM. Use `swift build` and `swift test`, then run `scjson-swift`. |
| Java | `java/` | Provision JDK 17 and Maven. Use `mvn -f java/pom.xml test` and `mvn -f java/pom.xml package`. Verify the produced shaded JAR path before running it. |
| Ruby | `ruby/` | Provision Ruby and Bundler. Run `bundle exec rspec` and `bundle exec ruby bin/scjson` from `ruby/`. |
| Lua | `lua/` | Provision Lua, LuaRocks, and Busted. Run `busted tests` and `lua bin/scjson` from `lua/`. |

Start with package admission and recovery from a Python deck, then add the writer and compare both directions. Keep the supported layout-edit and refusal cases on the lane's acceptance checklist. Return the commit or patch, exact command and artifact identity, shared-corpus receipt path, and remaining coverage. Raise common format changes with the orchestrator before changing the contract.

## Shared exchange smoke

Run from the primary scjson checkout with the reference Python environment and its PPTX extra available. Pass the public command's argument vector as JSON. Use absolute paths to the candidate build and a fresh output directory per lane and run.

```powershell
$env:PYTHONPATH = (Resolve-Path py).Path
$candidate = ConvertTo-Json -Compress -InputObject @('node', '<checkout>/js/bin/scjson.js')
python -B tests/pptx_corpus/interop/check.py <new-output-dir> --candidate-command $candidate
```

The runner checks each writer with both readers in tabular, bubble, and combined modes. It compares recovered SCJSON and inspects saved tag hyperlink destinations using the native object bindings. The default fixture comes from the existing authored-layout trial. It includes a mixed route, reciprocal tags, a targetless transition, and two case-distinct vendor extensions. Use repeated `--chart` arguments to add canonical SCJSON inputs.

The runner assumes the reference CLI flags `pptx export <file> --view <mode> -o <deck>` and `pptx import <deck> -o <file> --review <file>`. A lane can supply an argument adapter to its own converter. A reference-to-reference run validates the harness. Saved Office edit, reorder, fragment and refusal tests remain in the language qualification matrix.

To use a pinned Python source snapshot, set both `PYTHONPATH` and `SCJSON_PPTX_REFERENCE` to its `py` directory. Each receipt records the reference source hashes. For larger corpora, set `SCJSON_PPTX_REFERENCE_IN_PROCESS=1` to invoke the same Python command entry point in the test process while still launching the candidate CLI as a separate process.

Two focused runners use the same candidate command and separate output directories.

- `edit.py` changes native table and bubble coordinates, checks agreement and conflicts in combined decks, and verifies zero repeat edits after a view switch. Its mutations are Open XML controls.
- `refusals.py` detaches the presentation baseline relationship while keeping native tags. It checks a scoped preview with the matching baseline and current chart, plus refusal for missing or mismatched context. Native cross-deck paste remains a separate Office test.
