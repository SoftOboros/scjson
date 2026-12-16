# Reproducing generated models and bindings

Use the release environment for byte comparisons. The verified Linux versions
are Python 3.12.3, Pydantic 2.11.7, xsdata 25.7, xsdata-pydantic 24.5,
Black 25.1.0, Ruff 0.12.3 and Jinja2 3.1.6. These are generation inputs.
The supported runtime range is unchanged.

For an offline check, start in a disposable copy containing the pinned XSD
files and the pinned Swift sources. In `py/`, run the generation steps in
`gen_models.sh` starting at `python patch_execution_order.py --xsd`.
Exclude the download preamble. Preserve the original Git files for comparison.
Check the four model packages including their initializers, the XSD files
and the three patched schema copies. Then run each export into an empty
directory, once from the original models and once from the regenerated ones.

| CLI in `py/` | Compare with the Git files at the repository root |
|---|---|
| `python -m scjson schema -o <directory>` | `scjson.schema.json`, `js/scjson.schema.json`, `java/src/main/resources/scjson.schema.json` |
| `python -m scjson typescript -o <directory>` | `js/src/scjsonProps.ts` |
| `python -m scjson rust -o <directory>` | `rust/src/scjson_props.rs`, `js/src/scjson_props.rs` |
| `python -m scjson ruby -o <directory>` | `ruby/lib/scjson/types.rb` |
| `python -m scjson swift -o <directory>` | `swift/Sources/SCJSONKit/ScjsonTypes.swift` |

Run `python -m pytest -q tests/test_generation_reproducibility.py` in
`py/` for focused CLI checks. Compare the Swift output separately against
the nested revision. Exact schema reproduction requires the pinned toolchain.
For example, Pydantic 2.13.4 adds a string pattern for the Decimal
`Scxml.version` property. Preserve this difference when inspecting output
from that runtime. Never use an alternate runtime's schema to update the
release copies without reviewing the constraints.

The schema exporter emits UTF-8 with LF line endings and one final newline.
It omits a redundant `additionalProperties: true` on untyped
`other_attributes` maps. Explicit restrictions survive. Execution-order
property name restrictions follow the other validation keywords.
Generation orders typing imports and removes interpreter-dependent enum
docstring indentation before wrapping comments. These rules preserve the
checked-in model, binding and schema bytes.
