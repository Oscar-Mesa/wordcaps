[CmdletBinding()]
param(
    [Parameter(Mandatory)]
    [string] $FFmpegDirectory,

    [Parameter(Mandatory)]
    [string] $WhisperDirectory,

    [ValidateSet('base', 'large-v3')]
    [string] $Model = 'base',

    [string] $Python = 'python'
)

$ErrorActionPreference = 'Stop'
$ffmpeg = (Resolve-Path -LiteralPath $FFmpegDirectory).ProviderPath
$whisper = (Resolve-Path -LiteralPath $WhisperDirectory).ProviderPath
$bin = Join-Path $PSScriptRoot 'bin'
$models = Join-Path $PSScriptRoot 'models'
$venv = Join-Path $PSScriptRoot 'venv'
$temporary = Join-Path $PSScriptRoot 'tmp'

foreach ($file in @(("$ffmpeg\ffmpeg.exe"), ("$ffmpeg\ffprobe.exe"), ("$whisper\whisper-cli.exe"))) {
    if (-not (Test-Path -LiteralPath $file -PathType Leaf)) {
        throw "Required file not found: $file"
    }
}
New-Item -ItemType Directory -Force -Path $bin, $models, $temporary | Out-Null
Copy-Item -LiteralPath "$ffmpeg\ffmpeg.exe", "$ffmpeg\ffprobe.exe", "$whisper\whisper-cli.exe" -Destination $bin
Get-ChildItem -LiteralPath $whisper -File -Filter '*.dll' | Copy-Item -Destination $bin

& $Python -m venv $venv
if ($LASTEXITCODE -ne 0) { throw 'Could not create the Python environment. Pass the path to Python 3.11-3.13.' }
$pythonExe = Join-Path $venv 'Scripts\python.exe'
$pipCache = Join-Path $PSScriptRoot 'cache'
$repository = Split-Path -Parent $PSScriptRoot
& $pythonExe -m pip install --cache-dir $pipCache --editable $repository --requirement (Join-Path $PSScriptRoot 'requirements.txt')
if ($LASTEXITCODE -ne 0) { throw 'Could not install the Python dependencies.' }

$env:WORDCAPS_MODELS = $models
& (Join-Path $venv 'Scripts\wordcaps.exe') models download $Model
if ($LASTEXITCODE -ne 0) { throw 'Could not install the selected Whisper model.' }
if (-not (Test-Path -LiteralPath (Join-Path $PSScriptRoot 'Wordcaps.exe') -PathType Leaf)) {
    & (Join-Path $PSScriptRoot 'Build-Launcher.ps1')
}
