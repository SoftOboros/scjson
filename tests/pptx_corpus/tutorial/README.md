# Tutorial PowerPoint round trip

The Python CLI exported each of the 21 SCXML teaching examples as a table-only, bubble-only, and combined deck from the [pinned tutorial](../../../tutorial/Examples/README.md) at `a442d41ed4ba7b2fbb421699591e581ef538d55a`. The existing SCXML converter supplied the canonical SCJSON for each example. The harness checked the exact recovered chart bytes, layout review, rendered slide count, and both saved destinations for each continuation pair. [Per-file results](results.json)

| View | Decks | Slides | Saved continuation destinations |
| --- | ---: | ---: | ---: |
| Tabular | 21 | 139 | 586 |
| Bubble | 21 | 258 | 344 |
| Combined | 21 | 397 | 930 |

All 63 exports recovered the exact input SCJSON with zero proposed layout changes and zero diagnostics, both before and after save and reopen in Windows desktop PowerPoint 16.0 build 20228. The saved packages retained all 1,860 continuation destinations. Those counts come from link readback in the saved decks. An exact recovery checks structural and transition order, targetless transitions, self-loops, history, invoke declarations, and extension data as present in the canonical source. The 21 examples use derived display positions. Their no-op round trips therefore also checked that the CLI leaves those positions implicit.

The authored-layout control used a separate nested chart with an explicit position, an authored table origin, a line followed by a cubic, an outgoing label, and reciprocal tags. Each view recovered that layout byte for byte. Desktop PowerPoint then moved the first cubic control (510 to 530 px), the outgoing tag (640 to 656 px), and the label (89 to 97 px). The caption wording edit stayed in review. The three accepted positions survived a table-only export and then a bubble-only export with both links and zero further layout changes.

The test source comes from the tutorial submodule and retains its [license](../../../tutorial/LICENSE). The receipt records hashes rather than duplicating the tutorial charts in the test directory.

Run from the scjson checkout with the Python package and its PPTX extra available. The native commands use Windows desktop PowerPoint.

```powershell
$env:PYTHONPATH = (Resolve-Path py).Path
python -B tests/pptx_corpus/tutorial/check.py <output>
pwsh -File tests/pptx_corpus/tutorial/native.ps1 <output>
python -B tests/pptx_corpus/tutorial/check.py <output> --native
python -B tests/pptx_corpus/tutorial/edit.py <output>/authored
pwsh -File tests/pptx_corpus/tutorial/native-edit.ps1 <output>/authored
python -B tests/pptx_corpus/tutorial/edit.py <output>/authored --verify
```
