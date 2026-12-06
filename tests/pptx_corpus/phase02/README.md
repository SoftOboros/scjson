# Phase 02 PowerPoint layout receipt

Windows desktop PowerPoint 16.0 build 20228 saved the native edits on December 6, 2026. The chart has a nested `Working / Ready` state, a top-level `Done` state, an outgoing route with one line and one cubic, and paired sheet tags. `Ready` has an ordered targeted transition on `go` and a targetless transition on `again`. The test renderer starts each re-export with the SCJSON recovered on the preceding leg. The package and layout readers are the same modules used throughout the trial. [Field registration](../../../docs/schemas/other_attributes/pptx-layout-v1.md) · [Results and deck hashes](results.json)

| Trial | Observed result |
| --- | --- |
| Table → bubble → table | Native PowerPoint moved the table from x=65 to x=81, exchanged the first two row payloads, widened column two from 95 to 111 and increased the first physical row's height from 75 to 83. The position cell changed `Ready.x` from 110.125 to 160.125. The bubble reflected the shared position. The restored table retained its origin, column widths, row heights and authored row order. |
| Bubble → table → bubble | Native PowerPoint moved `Ready.y` from 100 to 112 and the output tag from x=360 to x=380. The table reflected the shared position. Reading the rendered bubble deck independently recovered all five original freeform points. The incoming tag and authored attachment intent stayed intact. |
| Save, reorder and reopen | PowerPoint reversed the two bubble slides. Both tag links reached their counterpart slides in the reopened slideshow, and another layout review returned zero changes. |
| Combined views | Matching edits to `Ready.x` produced one change. The competing edits of 150.125 and 160.125 produced one conflict that retained both alternatives. Applying only the table row order left both state positions intact. |
| Current chart | A concurrent `Ready.y` edit produced one conflict while the tag move remained eligible. An event change made the export stale and yielded zero proposed changes. |
| Frame and tolerance | Grouping with the tagged frame, scaling to 120% width and 80% height, rotating 24° and translating yielded zero proposed changes. A 0.009 pt shape move was ignored and a 0.011 pt move was reported. The direct cell change from 410 to 410.0001 px was reported. |
| SCXML converter | Two SCJSON → SCXML → SCJSON cycles on each accepted result recovered the exact SCJSON object, including transition order, the targetless transition, the extension strings and both spellings of the vendor key. The focused regression suite passed 412 tests with one existing Ruby CLI skip. |

The trial covers native position interpretation, explicit field acceptance and reconstruction by the test renderer. The path remained editable in PowerPoint, and this trial used its preservation as a control. It leaves native path-point and label ingestion, broader rendering, frameless recovery, and iState persistence and adoption to subsequent work.

Run from the scjson checkout with the repository Python environment, `python-pptx` for fixture rendering, and desktop PowerPoint. The slideshow check briefly opens the saved test deck.

```powershell
$env:PYTHONPATH = (Resolve-Path py).Path
python -B tests/pptx_corpus/phase02/roundtrip.py <output-directory>
```
