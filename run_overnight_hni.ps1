# run_overnight_hni.ps1 — Batch-Mode: 8h HNIs jagen, Sheet füllen
param(
    [int]$MaxPerKeyword = 15,
    [int]$PauseSeconds = 120,
    [switch]$Resume
)

$ErrorActionPreference = "Continue"
$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$timestamp = Get-Date -Format "yyyyMMdd_HHmm"
$logFile = Join-Path $scriptDir "overnight_hni_$timestamp.log"

$keywords = @(
    "Immobilien Berlin"
    "Bauunternehmen Berlin"
    "Projektentwicklung Berlin"
    "Wohnungsbau Berlin"
    "Gewerbeimmobilien Berlin"
    "Immobilien GmbH Berlin"
    "Bauträger Berlin"
    "Immobilienentwicklung Berlin"
)

$resumeFlag = if ($Resume) { "--resume" } else { "" }

Write-Host "=== OVERNIGHT HNI BATCH START: $(Get-Date) ===" | Tee-Object -FilePath $logFile
Write-Host "Keywords: $($keywords.Count), Max/Keyword: $MaxPerKeyword, Pause: ${PauseSeconds}s" | Tee-Object -FilePath $logFile -Append

$totalProcessed = 0
$totalErrors = 0

foreach ($kw in $keywords) {
    $startTime = Get-Date
    Write-Host "" | Tee-Object -FilePath $logFile -Append
    Write-Host "[$(Get-Date -Format 'HH:mm:ss')] START: $kw" -ForegroundColor Cyan | Tee-Object -FilePath $logFile -Append

    try {
        $args = @(
            "run_discovery_v3.py",
            "--schlagwort", $kw,
            "--max-results", $MaxPerKeyword,
            "--real-time-sheet",
            "--output", "both",
            "--min-score", "0.10"
        )
        if ($resumeFlag) { $args += $resumeFlag }

        & "$scriptDir\.venv\Scripts\python.exe" $args 2>&1 | Tee-Object -FilePath $logFile -Append

        if ($LASTEXITCODE -eq 0) {
            Write-Host "[$(Get-Date -Format 'HH:mm:ss')] OK: $kw" -ForegroundColor Green | Tee-Object -FilePath $logFile -Append
            $totalProcessed++
        } else {
            Write-Host "[$(Get-Date -Format 'HH:mm:ss')] ERROR (exit=$LASTEXITCODE): $kw" -ForegroundColor Red | Tee-Object -FilePath $logFile -Append
            $totalErrors++
        }
    } catch {
        Write-Host "[$(Get-Date -Format 'HH:mm:ss')] EXCEPTION: $_" -ForegroundColor Red | Tee-Object -FilePath $logFile -Append
        $totalErrors++
    }

    $duration = [math]::Round(((Get-Date) - $startTime).TotalMinutes, 1)
    Write-Host "  Duration: ${duration}min" | Tee-Object -FilePath $logFile -Append
    Write-Host "[$(Get-Date -Format 'HH:mm:ss')] Pause ${PauseSeconds}s..." | Tee-Object -FilePath $logFile -Append
    Start-Sleep -Seconds $PauseSeconds
}

Write-Host "" | Tee-Object -FilePath $logFile -Append
Write-Host "=== OVERNIGHT HNI BATCH END: $(Get-Date) ===" -ForegroundColor Green | Tee-Object -FilePath $logFile -Append
Write-Host "Processed: $totalProcessed keywords, Errors: $totalErrors" | Tee-Object -FilePath $logFile -Append
