<#
.SYNOPSIS
    Clones open-source reference repositories for Jarvis into vendor/references/.

.DESCRIPTION
    Safely clones OpenJarvis, Friday (Tony Stark Demo), Pipecat, and Piper TTS
    into vendor/references/ for architectural inspection and controlled reuse.
    - Verifies Git is installed.
    - Never overwrites existing Jarvis project files.
    - Skips already-cloned repositories and preserves local modifications.
    - Reports clear progress and error messages.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\scripts\clone_references.ps1
#>

[CmdletBinding()]
param(
    [switch]$ShallowClone = $true
)

$ErrorActionPreference = "Stop"

Write-Host "========================================" -ForegroundColor Cyan
Write-Host "  JARVIS — Reference Repository Setup"   -ForegroundColor Cyan
Write-Host "========================================" -ForegroundColor Cyan
Write-Host ""

# 1. Verify Git availability
$gitCmd = Get-Command git -ErrorAction SilentlyContinue
if (-not $gitCmd) {
    Write-Host "[ ERROR ] Git is not installed or not available in PATH." -ForegroundColor Red
    Write-Host "          Install Git for Windows from: https://git-scm.com/download/win" -ForegroundColor Yellow
    Write-Host "          Restart your terminal and run this script again." -ForegroundColor Yellow
    exit 1
}

$gitVersion = (& git --version)
Write-Host "[ OK    ] Found $gitVersion" -ForegroundColor Green

# 2. Resolve project root and vendor/references directory
$scriptDir   = Split-Path -Parent $MyInvocation.MyCommand.Path
$projectRoot = Split-Path -Parent $scriptDir
$vendorDir   = Join-Path $projectRoot "vendor\references"

if (-not (Test-Path $vendorDir)) {
    Write-Host "[ INFO  ] Creating directory: $vendorDir" -ForegroundColor Gray
    New-Item -ItemType Directory -Path $vendorDir -Force | Out-Null
}

# 3. Define reference repositories
$repositories = @(
    @{
        Name    = "openjarvis"
        Url     = "https://github.com/open-jarvis/openjarvis.git"
        License = "Apache-2.0"
        Purpose = "Agent orchestration, InferenceEngine abstraction, memory & tool design"
    },
    @{
        Name    = "friday-tony-stark-demo"
        Url     = "https://github.com/SAGAR-TAMANG/friday-tony-stark-demo.git"
        License = "MIT"
        Purpose = "Voice-agent separation and FastMCP tool communication patterns"
    },
    @{
        Name    = "pipecat"
        Url     = "https://github.com/pipecat-ai/pipecat.git"
        License = "BSD-2-Clause"
        Purpose = "Local streaming audio frame pipeline architecture"
    },
    @{
        Name    = "piper1-gpl"
        Url     = "https://github.com/OHF-Voice/piper1-gpl.git"
        License = "GPL-3.0-or-later"
        Purpose = "Offline neural text-to-speech engine"
    }
)

$successCount = 0
$skippedCount = 0
$failedCount  = 0

foreach ($repo in $repositories) {
    $name       = $repo.Name
    $url        = $repo.Url
    $targetPath = Join-Path $vendorDir $name

    Write-Host ""
    Write-Host "----------------------------------------" -ForegroundColor DarkGray
    Write-Host "[ REPO  ] $name ($($repo.License))" -ForegroundColor White
    Write-Host "          Purpose: $($repo.Purpose)" -ForegroundColor Gray
    Write-Host "          Target : $targetPath" -ForegroundColor Gray

    if (Test-Path $targetPath) {
        $gitMeta = Join-Path $targetPath ".git"
        if (Test-Path $gitMeta) {
            # Check for uncommitted local changes before touching anything
            $status = (& git -C $targetPath status --porcelain) 2>&1
            if ($status) {
                Write-Host "[ SKIP  ] Already cloned with local changes preserved." -ForegroundColor Yellow
            } else {
                Write-Host "[ SKIP  ] Already cloned (clean working tree). Skipping to avoid overwrite." -ForegroundColor Yellow
            }
            $skippedCount++
            continue
        } else {
            Write-Host "[ WARN  ] Target folder exists and is not a Git repository. Skipping for safety." -ForegroundColor Yellow
            $skippedCount++
            continue
        }
    }

    try {
        Write-Host "[ CLONE ] Cloning $url ..." -ForegroundColor Cyan
        $cloneArgs = @("clone")
        if ($ShallowClone) {
            $cloneArgs += @("--depth", "1")
        }
        $cloneArgs += @($url, $targetPath)

        & git @cloneArgs
        if ($LASTEXITCODE -ne 0) {
            throw "git clone exited with code $LASTEXITCODE"
        }

        Write-Host "[ OK    ] Cloned $name successfully." -ForegroundColor Green
        $successCount++
    }
    catch {
        Write-Host "[ ERROR ] Failed to clone $name : $_" -ForegroundColor Red
        $failedCount++
    }
}

Write-Host ""
Write-Host "========================================" -ForegroundColor Cyan
Write-Host "  Summary: $successCount cloned, $skippedCount skipped, $failedCount failed" -ForegroundColor White
Write-Host "========================================" -ForegroundColor Cyan
Write-Host "Note: Reference repositories are for inspection and documented reuse only." -ForegroundColor Gray
Write-Host "      Jarvis never imports arbitrary files directly from vendor/references/." -ForegroundColor Gray

if ($failedCount -gt 0) {
    exit 1
}
exit 0
