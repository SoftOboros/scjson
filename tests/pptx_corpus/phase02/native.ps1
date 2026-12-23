# Apply the Phase 02 fixture edits with desktop PowerPoint.
# Agent Name: scjson-pptx-native-layout-trial
# Part of the scjson project. Developed by Softoboros Technology Inc.
# Licensed under the BSD 1-Clause License.
param(
    [Parameter(Mandatory)][string]$Source,
    [Parameter(Mandatory)][string]$Output,
    [Parameter(Mandatory)][ValidateSet('table','bubble','conflict','resave','transform','tolerance','matching')][string]$Method
)
$ErrorActionPreference = 'Stop'
$app = New-Object -ComObject PowerPoint.Application
$deck = $app.Presentations.Open((Resolve-Path -LiteralPath $Source).Path, -1, 0, 0)
try {
    if ($Method -in @('table', 'conflict')) {
        $shape = $deck.Slides.Item('TABLE').Shapes.Item('GRID')
        $shape.IncrementLeft(12)
        $grid = $shape.Table
        for ($column = 1; $column -le $grid.Columns.Count; $column++) {
            $first = $grid.Cell(1, $column).Shape.TextFrame.TextRange
            $second = $grid.Cell(2, $column).Shape.TextFrame.TextRange
            $saved = $first.Text
            $first.Text = $second.Text
            $second.Text = $saved
        }
        $grid.Cell(2, 2).Shape.TextFrame.TextRange.Text = '160.125'
        $grid.Columns.Item(2).Width += 12
        $grid.Rows.Item(1).Height += 6
    }
    if ($Method -eq 'conflict') {
        $deck.Slides.Item('A').Shapes.Item('READY').IncrementLeft(30)
    }
    if ($Method -eq 'bubble') {
        $deck.Slides.Item('A').Shapes.Item('READY').IncrementTop(9)
        $deck.Slides.Item('A').Shapes.Item('OUT').IncrementLeft(15)
    }
    if ($Method -eq 'tolerance') {
        $deck.Slides.Item('A').Shapes.Item('READY').IncrementLeft(0.009)
        $deck.Slides.Item('A').Shapes.Item('READY').IncrementTop(0.011)
        $deck.Slides.Item('TABLE').Shapes.Item('GRID').Table.Cell(2, 2).Shape.TextFrame.TextRange.Text = '410.0001'
    }
    if ($Method -eq 'matching') {
        $deck.Slides.Item('A').Shapes.Item('READY').IncrementLeft(37.5)
        $deck.Slides.Item('TABLE').Shapes.Item('GRID').Table.Cell(1, 2).Shape.TextFrame.TextRange.Text = '160.125'
    }
    if ($Method -eq 'transform') {
        $group = $deck.Slides.Item('A').Shapes.Range().Group()
        $group.ScaleWidth(1.2, 0, 0)
        $group.ScaleHeight(0.8, 0, 0)
        $group.Rotation = 24
        $group.IncrementLeft(25)
    }
    if ($Method -eq 'resave') {
        $deck.Slides.Item('B').MoveTo(1)
    }
    $deck.SaveCopyAs($Output, 24)
    if ($Method -eq 'resave') {
        $saved = $app.Presentations.Open($Output, -1, 0, -1)
        try {
            $saved.SlideShowSettings.ShowType = 2
            $show = $saved.SlideShowSettings.Run()
            try {
                foreach ($sourceName in ('A','B')) {
                    $from = $saved.Slides.Item($sourceName)
                    $tag = if ($sourceName -eq 'A') { 'OUT' } else { 'IN' }
                    $destination = if ($sourceName -eq 'A') { 'B' } else { 'A' }
                    $peer = $saved.Slides.Item($destination)
                    $show.View.GotoSlide($from.SlideIndex)
                    $link = $from.Shapes.Item($tag).ActionSettings.Item(1).Hyperlink
                    if ($link.Address -or !$link.SubAddress) { throw "Missing internal link on $tag" }
                    $link.Follow()
                    $watch = [Diagnostics.Stopwatch]::StartNew()
                    do {
                        Start-Sleep -Milliseconds 90
                        $observed = $show.View.Slide.SlideID
                    } while ($observed -ne $peer.SlideID -and $watch.Elapsed.TotalSeconds -lt 3)
                    if ($observed -ne $peer.SlideID) { throw "Wrong internal link destination on $tag" }
                }
            }
            finally { $show.View.Exit() }
        }
        finally {
            $saved.Saved = -1
            $saved.Close()
        }
    }
    "$($app.Version) build $($app.Build)"
}
finally {
    $deck.Saved = -1
    $deck.Close()
}
