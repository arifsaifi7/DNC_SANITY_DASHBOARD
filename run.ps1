# Stops anything bound to PORT (default 8765), then starts the dashboard.
$port = if ($env:PORT) { [int]$env:PORT } else { 8765 }
$listeners = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue
foreach ($l in $listeners) {
    try {
        Stop-Process -Id $l.OwningProcess -Force -ErrorAction Stop
        Write-Host "Stopped PID $($l.OwningProcess) on port $port"
    } catch {
        Write-Host "Could not stop PID $($l.OwningProcess): $_"
    }
}
Set-Location $PSScriptRoot
python app.py
