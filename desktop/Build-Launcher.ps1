[CmdletBinding()]
param(
    [string] $Output
)

$ErrorActionPreference = 'Stop'
if (-not $Output) {
    $Output = Join-Path $PSScriptRoot 'Wordcaps.exe'
}
$compiler = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
if (-not (Test-Path -LiteralPath $compiler)) {
    throw 'The Windows .NET Framework C# compiler was not found.'
}
$source = Join-Path $PSScriptRoot 'launcher\Program.cs'
$target = [IO.Path]::GetFullPath($Output)
& $compiler /nologo /target:winexe /optimize+ /reference:System.Windows.Forms.dll "/out:$target" $source
if ($LASTEXITCODE -ne 0) {
    throw 'Could not build the Wordcaps launcher.'
}
Write-Output $target
