[CmdletBinding()]
param(
    [string] $OutputDirectory,
    [ValidatePattern('^\d+\.\d+\.\d+$')][string] $Version = '0.1.0'
)

$ErrorActionPreference = 'Stop'
$repository = Split-Path -Parent $PSScriptRoot
if (-not $OutputDirectory) {
    $OutputDirectory = Join-Path $repository 'dist'
}
$destination = (New-Item -Path $OutputDirectory -ItemType Directory -Force).FullName
$launcher = Join-Path $destination 'Wordcaps.exe'
$installer = Join-Path $destination 'Wordcaps-Setup.exe'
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

$compiler = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
$installerSource = Join-Path $PSScriptRoot 'installer\Program.cs'
$versionFile = Join-Path $destination 'installer-version.txt'
try {
    Set-Content -LiteralPath $versionFile -Value $Version -Encoding Ascii
    & $compiler /nologo /target:winexe /platform:x64 /optimize+ /reference:System.Windows.Forms.dll /reference:System.Drawing.dll /reference:System.IO.Compression.dll /reference:System.IO.Compression.FileSystem.dll "/resource:$archive,payload" "/resource:$versionFile,version" "/out:$installer" $installerSource
    if ($LASTEXITCODE -ne 0) { throw 'Could not compile the installer.' }
} finally {
    if (Test-Path -LiteralPath $versionFile) { Remove-Item -LiteralPath $versionFile }
}

$lines = foreach ($path in @($installer, $launcher, $archive)) {
    $hash = (Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash.ToLowerInvariant()
    "$hash  $([IO.Path]::GetFileName($path))"
}
$lines | Set-Content -LiteralPath $checksums -Encoding Ascii
