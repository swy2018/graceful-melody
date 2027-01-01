<#
.SYNOPSIS
    Authenticode SHA-256 signing helper for 丝竹雅韵 (Graceful Melody) Windows binaries & installers.
    Supports local PFX certificate, Windows Certificate Store thumbprint, or skips cleanly when unsigned.
#>
param(
    [Parameter(Mandatory = $true)]
    [string]$TargetFile,
    [string]$TimestampUrl = "http://timestamp.digicert.com"
)

$ErrorActionPreference = "Stop"
if (-not (Test-Path $TargetFile)) {
    throw "Target file not found: $TargetFile"
}

$signtool = Get-ChildItem "C:\Program Files (x86)\Windows Kits\10\bin\*\x64\signtool.exe" -ErrorAction SilentlyContinue |
    Sort-Object FullName -Descending | Select-Object -First 1 -ExpandProperty FullName

if ($env:SIGN_CERT_PFX_PATH -and -not (Test-Path -LiteralPath $env:SIGN_CERT_PFX_PATH -PathType Leaf)) {
    throw "Configured PFX file not found."
}
if (-not $signtool) {
    if ($env:SIGN_CERT_PFX_PATH -or $env:SIGN_CERT_THUMBPRINT) { throw "Signing requested but signtool is missing." }
    Write-Host "[SIGN] signtool.exe not found in Windows SDK; skipping local signing."
    exit 0
}

if ($env:SIGN_CERT_PFX_PATH -and (Test-Path $env:SIGN_CERT_PFX_PATH)) {
    Write-Host "[SIGN] Signing $TargetFile with PFX certificate..."
    $args = @("sign", "/fd", "SHA256", "/tr", $TimestampUrl, "/td", "SHA256", "/f", $env:SIGN_CERT_PFX_PATH)
    if ($env:SIGN_CERT_PFX_PASSWORD) {
        $args += @("/p", $env:SIGN_CERT_PFX_PASSWORD)
    }
    $args += $TargetFile
    & $signtool @args
    if ($LASTEXITCODE -ne 0) { throw "signtool failed with exit code $LASTEXITCODE" }
    & $signtool verify /pa $TargetFile
    exit $LASTEXITCODE
}

if ($env:SIGN_CERT_THUMBPRINT) {
    Write-Host "[SIGN] Signing $TargetFile with certificate store thumbprint..."
    & $signtool sign /fd SHA256 /tr $TimestampUrl /td SHA256 /sha1 $env:SIGN_CERT_THUMBPRINT $TargetFile
    if ($LASTEXITCODE -ne 0) { throw "signtool failed with exit code $LASTEXITCODE" }
    & $signtool verify /pa $TargetFile
    exit $LASTEXITCODE
}

Write-Host "[SIGN] No local signing cert configured (SIGN_CERT_PFX_PATH / SIGN_CERT_THUMBPRINT). Use SignPath Foundation OSS CI for free public signing."
exit 0
