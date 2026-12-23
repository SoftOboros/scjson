# Edit the standalone authored-layout fixture in desktop PowerPoint.
# Agent Name: scjson-pptx-native-route-edit
# Part of the scjson project. Developed by Softoboros Technology Inc.
# Licensed under the BSD 1-Clause License.
param([Parameter(Mandatory)][string]$Directory)
$ErrorActionPreference = 'Stop'
$output = (Resolve-Path -LiteralPath $Directory).Path
$app = New-Object -ComObject PowerPoint.Application
$deck = $app.Presentations.Open((Join-Path $output 'both.pptx'), -1, 0, 0)
try {
    $detail = $deck.Slides.Item('B-002')
    $route = $detail.Shapes.Item('ROUTE-B-002-S0003-0-0-OUTGOING')
    if ($route.Nodes.Count -ne 5) { throw 'Expected a native line and cubic.' }
    $point = $route.Nodes.Item(3).Points
    $row = $point.GetLowerBound(0)
    $column = $point.GetLowerBound(1)
    $route.Nodes.SetPosition(3, [single]($point.GetValue($row,$column)+15), [single]$point.GetValue($row,$column+1))
    $detail.Shapes.Item('OUT-PAIR-B-S0003-0-0').IncrementLeft(12)
    $label = $detail.Shapes.Item('LABEL-B-002-S0003-0-0-OUTGOING')
    $label.IncrementTop(6)
    $label.TextFrame.TextRange.Text = 'edited caption'
    $deck.SaveCopyAs((Join-Path $output 'edited.pptx'), 24)
}
finally {
    $deck.Saved = -1
    $deck.Close()
}
