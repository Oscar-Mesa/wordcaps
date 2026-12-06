[CmdletBinding()]
param(
    [Parameter(Mandatory)][string] $Destination,
    [Parameter(Mandatory)][ValidatePattern('^\d+\.\d+\.\d+$')][string] $Version
)

$ErrorActionPreference = 'Stop'
$source = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$release = Join-Path $Destination $Version
$desktop = Join-Path $release 'desktop'
$cache = Join-Path $desktop 'cache'
$bin = Join-Path $desktop 'bin'
$models = Join-Path $desktop 'models'
$temporary = Join-Path $desktop 'tmp'
$downloads = Join-Path $cache 'downloads'
$null = New-Item -ItemType Directory -Force -Path $release,$desktop,$cache,$bin,$models,$temporary,$downloads

foreach ($entry in @('LICENSE','README.md','pyproject.toml','src','desktop')) {
    $item = Join-Path $source $entry
    if (Test-Path -LiteralPath $item -PathType Container) {
        Copy-Item -LiteralPath $item -Destination $release -Recurse -Force
    } else {
        Copy-Item -LiteralPath $item -Destination $release -Force
    }
}

function Install-Tools {
    param([string] $Name, [string] $Url, [string] $Checksum, [string[]] $Executables,
          [switch] $IncludeDlls)
    $archive = Join-Path $downloads "$Name.zip"
    $unpacked = Join-Path $downloads "$Name-files"
    if (-not (Test-Path -LiteralPath $archive) -or
        (Get-FileHash -LiteralPath $archive).Hash -ne $Checksum) {
        $part = "$archive.part"
        curl.exe --fail --location --retry 2 --silent --show-error $Url -o $part
        if ($LASTEXITCODE -ne 0 -or (Get-FileHash -LiteralPath $part).Hash -ne $Checksum) {
            throw "Could not download or verify $Name."
        }
        Move-Item -LiteralPath $part -Destination $archive -Force
    }
    Expand-Archive -LiteralPath $archive -DestinationPath $unpacked -Force
    foreach ($exe in $Executables) {
        $file = Get-ChildItem -LiteralPath $unpacked -Recurse -File -Filter $exe |
            Select-Object -First 1
        if (-not $file) { throw "Missing $exe in the $Name archive." }
        Copy-Item -LiteralPath $file.FullName -Destination $bin -Force
        if ($IncludeDlls) {
            Get-ChildItem -LiteralPath $file.DirectoryName -File -Filter '*.dll' |
                Copy-Item -Destination $bin -Force
        }
    }
}

Write-Output 'Preparing Python tools...'
Install-Tools 'uv' 'https://github.com/astral-sh/uv/releases/download/0.13.13/uv-x86_64-pc-windows-msvc.zip' 'b656d0fee47bfac6d2656743c74131b248aaadcfa7359fa0b0c05b07d8ed576a' @('uv.exe')
Write-Output 'Installing FFmpeg...'
Install-Tools 'ffmpeg' 'https://github.com/GyanD/codexffmpeg/releases/download/9.1/ffmpeg-9.1-essentials_build.zip' 'b9bbbb3acece000cbeec994f856649354e52c773807841e78908374b24d658fd' @('ffmpeg.exe','ffprobe.exe')
Write-Output 'Installing Whisper with Vulkan...'
Install-Tools 'whisper-cli' 'https://github.com/SubtitleEdit/support-files/releases/download/whispercpp-195/whisper-vulkan-x64.zip' '89f2c36455939ad42e08b2107bd6b47105b6d9c1a2b0916cbb500ec27deb520a' @('whisper-cli.exe') -IncludeDlls

$env:UV_CACHE_DIR = $cache
$env:UV_PYTHON_INSTALL_DIR = Join-Path $desktop 'python'
$env:UV_PYTHON_BIN_DIR = $bin
$env:WORDCAPS_MODELS = $models
$env:TEMP = $temporary
$env:TMP = $temporary
$env:PATH = "$bin;$env:PATH"
$uv = Join-Path $bin 'uv.exe'
$venv = Join-Path $desktop 'venv'
$python = Join-Path $venv 'Scripts\python.exe'
Write-Output 'Installing Python and the editor...'
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
    & $uv venv --managed-python --python 3.13.18 $venv
    if ($LASTEXITCODE -ne 0) { throw 'Could not install Python 3.13.' }
}
& $uv pip install --python $python --editable $release --requirement (Join-Path $desktop 'requirements.txt')
if ($LASTEXITCODE -ne 0) { throw 'Could not install the editor dependencies.' }
& $python -c 'from PySide6.QtMultimedia import QMediaPlayer; import wordcaps'
if ($LASTEXITCODE -ne 0) { throw 'The installed editor dependencies did not load.' }

Write-Output 'Downloading the multilingual Whisper base model...'
& (Join-Path $venv 'Scripts\wordcaps.exe') models download base
if ($LASTEXITCODE -ne 0) { throw 'Could not install the default Whisper model.' }

$launcher = Join-Path $desktop 'Wordcaps.exe'
if ($env:WORDCAPS_INSTALL_NO_SHORTCUT -ne '1') {
    $shell = New-Object -ComObject WScript.Shell
    $startMenu = [Environment]::GetFolderPath('Programs')
    if ($startMenu) {
        $shortcut = $shell.CreateShortcut((Join-Path $startMenu 'Wordcaps Desktop.lnk'))
        $shortcut.TargetPath = $launcher
        $shortcut.WorkingDirectory = $desktop
        $shortcut.Description = 'Wordcaps Desktop Subtitle Editor'
        $shortcut.Save()
    }
}
Write-Output 'Wordcaps is ready.'
