[CmdletBinding()]
param([string] $OutputDirectory)

$ErrorActionPreference = 'Stop'
$repository = Split-Path -Parent $PSScriptRoot
if (-not $OutputDirectory) {
    $OutputDirectory = Join-Path $repository 'dist'
}
$destination = (New-Item -Path $OutputDirectory -ItemType Directory -Force).FullName
$launcher = Join-Path $destination 'Wordcaps.exe'
$archive = Join-Path $destination 'Wordcaps-Windows.zip'
$checksums = Join-Path $destination 'SHA256SUMS.txt'

& (Join-Path $PSScriptRoot 'Build-Launcher.ps1') -Output $launcher
git -C $repository archive --format=zip "--output=$archive" HEAD -- LICENSE README.md pyproject.toml src desktop
if ($LASTEXITCODE -ne 0) {
    throw 'Could not package the committed Wordcaps files.'
}

Add-Type -AssemblyName System.IO.Compression
Add-Type -AssemblyName System.IO.Compression.FileSystem
$zip = [IO.Compression.ZipFile]::Open($archive, [IO.Compression.ZipArchiveMode]::Update)
try {
    [IO.Compression.ZipFileExtensions]::CreateEntryFromFile(
        $zip, $launcher, 'desktop/Wordcaps.exe'
    ) | Out-Null
} finally {
    $zip.Dispose()
}

$lines = foreach ($path in @($launcher, $archive)) {
    $hash = (Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash.ToLowerInvariant()
    "$hash  $([IO.Path]::GetFileName($path))"
}
$lines | Set-Content -LiteralPath $checksums -Encoding Ascii
