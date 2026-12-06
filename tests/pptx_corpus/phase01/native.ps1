# Exercise the scjson presentation carrier with desktop PowerPoint.
# Agent Name: scjson-pptx-native-trial
# Part of the scjson project. Developed by Softoboros Technology Inc.
# Licensed under the BSD 1-Clause License.
param([Parameter(Mandatory)][string]$Directory, [switch]$TemplatesOnly, [switch]$UseExistingSources)
$ErrorActionPreference = 'Stop'
$out = (Resolve-Path -LiteralPath $Directory).Path
$app = New-Object -ComObject PowerPoint.Application
$opened = [Collections.Generic.List[object]]::new()

function New-Deck {
    $doc = $app.Presentations.Add(0)
    $opened.Add($doc)
    $doc.PageSetup.SlideWidth = 960
    $doc.PageSetup.SlideHeight = 540
    return $doc
}

function Open-Deck([string]$filename, [bool]$visible = $false) {
    $doc = $app.Presentations.Open((Join-Path $out "$filename.pptx"), -1, 0, $(if ($visible) { -1 } else { 0 }))
    $opened.Add($doc)
    return $doc
}

function Save-Copy($doc, [string]$filename) {
    $doc.SaveCopyAs((Join-Path $out "$filename.pptx"), 24)
}

function Close-Deck($doc) {
    $doc.Saved = -1
    $doc.Close()
    [void]$opened.Remove($doc)
}

function Add-Identity($shape, $manifest, [string]$id, [string]$digest) {
    $descriptor = $manifest.objects.$id
    $shape.Name = "SCJSON $id"
    $shape.Tags.Add('SCJSON_INSTANCE', $manifest.instance)
    $shape.Tags.Add('SCJSON_BASELINE', $digest)
    $shape.Tags.Add('SCJSON_OBJECT', $id)
    $shape.Tags.Add('SCJSON_VIEW', $descriptor.view)
    $shape.Tags.Add('SCJSON_SHEET', $descriptor.sheet)
    $shape.Tags.Add('SCJSON_ROLE', $descriptor.role)
    if ($descriptor.pair) { $shape.Tags.Add('SCJSON_PAIR', $descriptor.pair) }
}

function Add-Link($shape, $peer) {
    $action = $shape.ActionSettings.Item(1)
    $action.Action = 7
    $action.Hyperlink.SubAddress = "$($peer.SlideID),$($peer.SlideIndex),$($peer.Name)"
}

function Make-Source([string]$name) {
    $doc = New-Deck
    $manifestPath = Join-Path $out "$name-manifest.json"
    $manifest = Get-Content -Raw -LiteralPath $manifestPath | ConvertFrom-Json
    $hash = (Get-FileHash -LiteralPath $manifestPath).Hash
    if (!$TemplatesOnly) {
        $part = $doc.CustomerData.Add()
        if (!$part.LoadXML((Get-Content -Raw -LiteralPath (Join-Path $out "$name-baseline.xml")))) {
            throw 'PowerPoint could not load the presentation baseline.'
        }
    }
    $a = $doc.Slides.Add(1, 12)
    $a.Name = 'BubbleA'
    $b = $doc.Slides.Add(2, 12)
    $b.Name = 'BubbleB'
    $t = $doc.Slides.Add(3, 12)
    $t.Name = 'Tabular'
    $outputTag = $a.Shapes.AddShape(52, 300.25, 200, 170, 40)
    $outputTag.TextFrame.TextRange.Text = 'To Done'
    Add-Identity $outputTag $manifest 'OUT' $hash
    $inputTag = $b.Shapes.AddShape(52, 90, 140, 170, 40)
    $inputTag.TextFrame.TextRange.Text = 'From Ready'
    Add-Identity $inputTag $manifest 'IN' $hash
    $table = $t.Shapes.AddTable(2, 2, 75, 110, 372.625, 100)
    $table.Table.Cell(1, 1).Shape.TextFrame.TextRange.Text = 'State'
    $table.Table.Cell(1, 2).Shape.TextFrame.TextRange.Text = 'Event'
    $table.Table.Cell(2, 1).Shape.TextFrame.TextRange.Text = 'Ready'
    $table.Table.Cell(2, 2).Shape.TextFrame.TextRange.Text = 'go'
    Add-Identity $table $manifest 'TABLE' $hash
    Add-Link $outputTag $b
    Add-Link $inputTag $a
    $filename = if ($TemplatesOnly) { "$name-template.pptx" } else { "$name.pptx" }
    $doc.SaveAs((Join-Path $out $filename), 24)
    Close-Deck $doc
}

function Follow-Pair($doc) {
    $doc.SlideShowSettings.ShowType = 2
    $show = $doc.SlideShowSettings.Run()
    try {
        foreach ($source in 'BubbleA','BubbleB') {
            $from = $doc.Slides.Item($source)
            $peer = $doc.Slides.Item($(if ($source -eq 'BubbleA') { 'BubbleB' } else { 'BubbleA' }))
            $show.View.GotoSlide($from.SlideIndex)
            if ($show.View.Slide.SlideID -ne $from.SlideID) { throw 'Could not set slideshow source.' }
            $link = $from.Shapes.Item(1).ActionSettings.Item(1).Hyperlink
            if ($link.Address -or !$link.SubAddress) { throw 'Missing internal link.' }
            $link.Follow()
            $watch = [Diagnostics.Stopwatch]::StartNew()
            do {
                Start-Sleep -Milliseconds 90
                $observed = $show.View.Slide.SlideID
            } while ($observed -ne $peer.SlideID -and $watch.Elapsed.TotalSeconds -lt 3)
            if ($observed -ne $peer.SlideID) { throw 'The internal link reached the wrong slide.' }
            [ordered]@{from=$source; to=$peer.Name; expectedSlideID=$peer.SlideID; observedSlideID=$observed}
        }
    } finally { $show.View.Exit() }
}

function Paste-Shape($sourceShape, $targetSlide) {
    $sourceShape.Copy()
    for ($i = 0; $i -lt 5; $i++) {
        try { return $targetSlide.Shapes.Paste().Item(1) }
        catch { if ($i -eq 4) { throw }; Start-Sleep -Milliseconds 220 }
    }
}

try {
    if (!$UseExistingSources) {
        Make-Source 'source'
        Make-Source 'other'
    }
    if ($TemplatesOnly) { return }
    $source = Open-Deck 'source'
    $initialOrder = @($source.Slides | ForEach-Object Name)
    Save-Copy $source 'reopened'
    Close-Deck $source
    $source = Open-Deck 'reopened' $true
    $reopenJumps = @(Follow-Pair $source)
    $source.Slides.Item(3).MoveTo(1)
    Save-Copy $source 'reordered'
    Close-Deck $source
    $source = Open-Deck 'reordered' $true
    $reordered = @($source.Slides | ForEach-Object Name)
    $reorderJumps = @(Follow-Pair $source)

    $selection = Open-Deck 'reopened'
    $selection.Slides.Item('Tabular').Delete()
    Save-Copy $selection 'selected'
    Close-Deck $selection
    $selection = Open-Deck 'reopened'
    $selection.Slides.Item('BubbleB').Delete()
    $selection.Slides.Item('BubbleA').Delete()
    Save-Copy $selection 'selected-table'
    Close-Deck $selection

    $dest = New-Deck
    $destPart = $dest.CustomerData.Add()
    if (!$destPart.LoadXML('<note xmlns="urn:other-presentation">Unrelated</note>')) { throw 'Cannot add control XML.' }
    $existing = $dest.Slides.Add(1, 12)
    $existing.Name = 'Existing'
    $existingShape = $existing.Shapes.AddTextbox(1, 40, 50, 200, 40)
    $existingShape.TextFrame.TextRange.Text = 'Existing deck'
    $scratchSlide = $dest.Slides.Add(2, 12)
    $tag = Paste-Shape $source.Slides.Item('BubbleA').Shapes.Item(1) $scratchSlide
    $tag.IncrementLeft(18)
    $dest.SaveAs((Join-Path $out 'shape-paste.pptx'), 24)
    Close-Deck $dest

    $dest = New-Deck
    [void]$dest.Slides.Add(1, 12)
    [void](Paste-Shape $source.Slides.Item('Tabular').Shapes.Item(1) $dest.Slides.Item(1))
    Save-Copy $dest 'table-paste'
    Close-Deck $dest

    $dest = New-Deck
    [void]$dest.Slides.Add(1, 12)
    $source.Slides.Item('BubbleA').Copy()
    for ($i = 0; $i -lt 5; $i++) {
        try { [void]$dest.Slides.Paste(2); break }
        catch { if ($i -eq 4) { throw }; Start-Sleep -Milliseconds 220 }
    }
    Save-Copy $dest 'slide-paste'
    Close-Deck $dest

    $paired = New-Deck
    [void]$paired.Slides.Add(1, 12)
    foreach ($sheetName in 'BubbleB','BubbleA') {
        $target = $paired.Slides.Add($paired.Slides.Count + 1, 12)
        $target.Name = $sheetName
        [void](Paste-Shape $source.Slides.Item($sheetName).Shapes.Item(1) $target)
    }
    Save-Copy $paired 'paired-paste'
    $supplied = Join-Path $out 'source-manifest.json'
    $manifest = Get-Content -Raw -LiteralPath $supplied | ConvertFrom-Json
    $baselineHash = (Get-FileHash -LiteralPath $supplied).Hash
    $bound = @{}
    foreach ($slide in $paired.Slides) {
        foreach ($shape in $slide.Shapes) {
            if (!$shape.Tags.Item('SCJSON_OBJECT')) { continue }
            if ($shape.Tags.Item('SCJSON_INSTANCE') -ne $manifest.instance -or
                $shape.Tags.Item('SCJSON_BASELINE') -ne $baselineHash) { throw 'Pair does not match the supplied baseline.' }
            $bound.Add($shape.Tags.Item('SCJSON_OBJECT'), $shape)
        }
    }
    foreach ($pair in $manifest.pairs.PSObject.Properties) {
        $from, $to = $pair.Value
        foreach ($key in $from, $to) {
            if ($bound[$key].Tags.Item('SCJSON_PAIR') -ne $pair.Name) { throw 'Unexpected pair identity.' }
        }
        Add-Link $bound[$from] $bound[$to].Parent
        Add-Link $bound[$to] $bound[$from].Parent
    }
    Save-Copy $paired 'rebound'
    Close-Deck $paired
    $paired = Open-Deck 'rebound' $true
    $reboundJumps = @(Follow-Pair $paired)
    Close-Deck $paired

    $other = Open-Deck 'other'
    [void](Paste-Shape $other.Slides.Item('BubbleA').Shapes.Item(1) $source.Slides.Item('BubbleA'))
    Save-Copy $source 'mixed'
    Close-Deck $other
    Close-Deck $source

    $duplicate = Open-Deck 'reopened'
    [void]$duplicate.Slides.Item('BubbleA').Shapes.Item(1).Duplicate()
    Save-Copy $duplicate 'duplicate'
    Close-Deck $duplicate
    [ordered]@{powerPointVersion=$app.Version; build=$app.Build; initialOrder=$initialOrder; reordered=$reordered;
        linksAfterReopen=$reopenJumps; linksAfterReorder=$reorderJumps; linksAfterRebuild=$reboundJumps} |
        ConvertTo-Json -Depth 5 | Set-Content -LiteralPath (Join-Path $out 'native.json')
} finally {
    foreach ($doc in $opened) { $doc.Saved = -1; $doc.Close() }
    if ($app.Presentations.Count -eq 0) { $app.Quit() }
}
