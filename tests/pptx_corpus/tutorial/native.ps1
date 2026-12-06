# Save and reopen all tutorial exports in the installed desktop PowerPoint.
# Agent Name: scjson-pptx-tutorial-native
# Part of the scjson project. Developed by Softoboros Technology Inc.
# Licensed under the BSD 1-Clause License.
param([Parameter(Mandatory)][string]$Directory)
$ErrorActionPreference = 'Stop'
$output = (Resolve-Path -LiteralPath $Directory).Path
$exports = Join-Path $output 'decks'
$native = Join-Path $output 'native'
$app = New-Object -ComObject PowerPoint.Application
$checks = foreach ($file in Get-ChildItem -LiteralPath $exports -Filter '*.pptx' -File -Recurse | Sort-Object FullName) {
    $name = [IO.Path]::GetRelativePath($exports, $file.FullName)
    $destination = Join-Path $native $name
    [void][IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($destination))
    $deck = $app.Presentations.Open($file.FullName, -1, 0, 0)
    try {
        $slideCount = $deck.Slides.Count
        $deck.SaveCopyAs($destination, 24)
    }
    finally {
        $deck.Saved = -1
        $deck.Close()
    }
    $reopened = $app.Presentations.Open($destination, -1, 0, 0)
    try {
        if ($reopened.Slides.Count -ne $slideCount) { throw "Slide count changed for $name" }
        [ordered]@{ deck = $name.Replace('\','/'); slides = $slideCount }
        Write-Host "$name · $slideCount slides"
    }
    finally {
        $reopened.Saved = -1
        $reopened.Close()
    }
}
[ordered]@{ powerpoint = "$($app.Version) build $($app.Build)"; reopened = @($checks) } |
    ConvertTo-Json -Depth 4 | Set-Content -LiteralPath (Join-Path $output 'native-save.json') -Encoding utf8
