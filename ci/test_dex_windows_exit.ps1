# Run only against the newly built payload on an isolated GitHub Windows runner.
$ErrorActionPreference = 'Stop'
if ($env:GITHUB_ACTIONS -ne 'true' -or $env:DEX_RUNNER_ENVIRONMENT -ne 'github-hosted') {
    throw 'This check requires a GitHub-hosted runner.'
}
$exe = (Resolve-Path '.\rustdesk\rustdesk.exe').Path
$env:DEX_PORTABLE_EXE_PATH = $exe
$key = 'HKCU:\Software\DEXRemote'
New-Item -Path $key -Force | Out-Null
if (Get-ItemProperty -LiteralPath $key -Name CloseToTray -ErrorAction SilentlyContinue) {
    throw 'Expected a clean Windows profile.'
}
New-NetFirewallRule -DisplayName 'DEX isolated exit test' -Direction Outbound -Program $exe -Action Block | Out-Null
New-NetFirewallRule -DisplayName 'DEX isolated listener' -Direction Inbound -Program $exe -Action Block | Out-Null
function Wait-DexWindow($process) {
    for ($i = 0; $i -lt 150; $i++) {
        $process.Refresh()
        if ($process.HasExited) { throw 'Window exited early' }
        if ($process.MainWindowHandle -ne 0 -and $process.MainWindowTitle -eq 'DEX Remote') { return }
        Start-Sleep -Milliseconds 200
    }
    throw 'DEX window did not appear'
}
function Get-DexProcesses {
    Get-Process -Name rustdesk -ErrorAction SilentlyContinue | Where-Object { $_.Path -eq $exe }
}
for ($cycle = 1; $cycle -le 20; $cycle++) {
    $app = Start-Process -FilePath $exe -PassThru
    Wait-DexWindow $app
    if ($cycle -eq 1) {
        New-ItemProperty -Path $key -Name CloseToTray -PropertyType String -Value '1' | Out-Null
        if (!$app.CloseMainWindow()) { throw 'Unable to request tray close' }
        Start-Sleep -Seconds 2
        $app.Refresh()
        if ($app.HasExited -or $app.MainWindowHandle -ne 0) { throw 'Expected hidden main window' }
        $second = Start-Process -FilePath $exe -PassThru
        if (!$second.WaitForExit(10000) -or $second.ExitCode -ne 0) { throw 'Duplicate launch failed' }
        Wait-DexWindow $app
        Remove-ItemProperty -LiteralPath $key -Name CloseToTray
    }
    Write-Host "Cycle $cycle PID $($app.Id) RAM $($app.WorkingSet64) CPU $($app.CPU)"
    $deadline = [DateTime]::UtcNow.AddSeconds(10)
    if (!$app.CloseMainWindow()) { throw 'Unable to request full close' }
    if (!$app.WaitForExit(10000)) { throw "Window stuck in cycle $cycle" }
    if ($app.ExitCode -ne 0) { throw "Unexpected exit code $($app.ExitCode)" }
    $app.Dispose()
    while (@(Get-DexProcesses).Count) {
        if ([DateTime]::UtcNow -gt $deadline) { throw "Residual processes in cycle $cycle" }
        Start-Sleep -Milliseconds 200
    }
}
