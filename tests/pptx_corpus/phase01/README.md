# Phase 01 native carrier trial

On December 6, 2026, PowerPoint 16.0 build 20228 saved a synthetic deck with a presentation-level custom XML baseline, two linked bubble tags and an editable table. The baseline used SCJSON emitted by the existing Python converter and position values for both views. The test read the package independently of PowerPoint after each operation. [Phase 01 contract](../../../docs/concepts/SCJSON-PPTX-01-CONCEPTS.md)

| Native operation | What survived | Reader result |
| --- | --- | --- |
| Save, reopen and reorder all three slides | Presentation relationship to `customXml/item1.xml`, byte-identical manifest and SCJSON payload, identity tags and correct tag links | Complete recovery and zero inferred positional changes |
| Delete either view in a saved copy | The complete baseline, including the omitted view's positions | Recovery for an explicitly selected scope. A complete deck claim receives a scope diagnostic. |
| Paste a bubble shape, native table, or whole slide into another deck | Logical object tags. The source presentation's baseline was absent. | Matching baseline and explicit object scope required. |
| Move the pasted output tag 18 pt right | Its object, export and baseline identifiers | Exact source baseline yielded one change, x from 300.25 to 318.25 pt. A different export instance or digest was refused. |
| Paste both bubble tags into another deck | Both tags. The reverse link pointed to the existing destination slide. | Rebuilding the links from the matched baseline restored both directions in the reopened slideshow. |
| Add a duplicate tag or a tag from a second export | Original baseline and ambiguous object set | Duplicate and mixed-instance diagnostics. The reader offered no layout changes. |

The native session followed two links after reopen, two after reorder and two after rebuilding the pasted pair. The matched-fragment path returned scoped observations without returning a recovered chart. The trial uses a small package reader in this corpus. It qualifies the carrier and matching behavior of these specimens. The reusable codec, per-view field coverage and product adoption follow their own gates.

## Replay

From the scjson repository root, set `PYTHONPATH` to its `py` directory. Use a new output directory and a Windows desktop with PowerPoint installed.

```powershell
python -B tests/pptx_corpus/phase01/fixture.py prepare <output-directory>
pwsh -NoProfile -File tests/pptx_corpus/phase01/native.ps1 -Directory <output-directory>
python -B tests/pptx_corpus/phase01/fixture.py verify <output-directory>
```

`native.json` records the slide show destinations. `package-readback.json` records package and baseline digests, object tags, link targets, and reader outcomes.

## Replay with the Python codec

Run `prepare` as above in a fresh directory. Then let PowerPoint create native tagged templates, embed the baseline through scjson, and reopen through PowerPoint.

```powershell
pwsh -NoProfile -File tests/pptx_corpus/phase01/native.ps1 -Directory <output-directory> -TemplatesOnly
python -B tests/pptx_corpus/phase01/fixture.py embed <output-directory>
pwsh -NoProfile -File tests/pptx_corpus/phase01/native.ps1 -Directory <output-directory> -UseExistingSources
python -B tests/pptx_corpus/phase01/fixture.py verify-codec <output-directory>
```

`verify-codec` keeps the independent package readback and compares it with the reusable reader. It adds `codec-readback.json` with the admitted scopes, objects, pair destinations and refusals.
