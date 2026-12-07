# Collects everything needed to diagnose a failed / rolled-back DyeMaster Pro update.
# Run:  powershell -ExecutionPolicy Bypass -File collect_update_diagnostics.ps1
# Output: DyeMaster_update_diagnostics.txt on the Desktop (contains file paths and log text only).
$ErrorActionPreference = 'Continue'
$out = Join-Path ([Environment]::GetFolderPath('Desktop')) 'DyeMaster_update_diagnostics.txt'
$root = Join-Path $env:LOCALAPPDATA 'DyeMasterPro'
$install = Join-Path $env:LOCALAPPDATA 'Programs\DyeMaster Pro'
$lines = New-Object System.Collections.Generic.List[string]
try {
function Section($title) { $lines.Add(''); $lines.Add('=== ' + $title + ' ===') }
function Tail($path, $n) { if (Test-Path -LiteralPath $path) { Get-Content -LiteralPath $path -Tail $n -ErrorAction SilentlyContinue | ForEach-Object { $lines.Add([string]$_) } } else { $lines.Add('(missing) ' + $path) } }

Section 'Machine'
$lines.Add((Get-Date -Format o)); $lines.Add([Environment]::OSVersion.VersionString); $lines.Add("User: $env:USERNAME")

Section 'Installed application'
$exe = Join-Path $install 'DyeMasterPro.exe'
if (Test-Path -LiteralPath $exe) {
  $vi = (Get-Item -LiteralPath $exe).VersionInfo
  $lines.Add("exe: $exe"); $lines.Add("size: $((Get-Item -LiteralPath $exe).Length)")
  $lines.Add("ProductName=$($vi.ProductName) FileVersion=$($vi.FileVersion)")
  $lines.Add("SHA256: $((Get-FileHash -LiteralPath $exe -Algorithm SHA256).Hash)")
} else { $lines.Add('DyeMasterPro.exe NOT FOUND at ' + $exe) }
Tail (Join-Path $install 'version.txt') 3

Section 'Update transaction journal (_update_transaction.json)'
Tail (Join-Path $root '_update_transaction.json') 80
Section 'Last failure reason'
Tail (Join-Path $root '_update_failure_reason.txt') 5
Section 'updater.log (last 150 lines)'
Tail (Join-Path $root 'logs\updater.log') 150
Section 'startup_trace.log (last 80 lines)'
Tail (Join-Path $root 'logs\startup_trace.log') 80

Section 'Update folder contents'
if (Test-Path -LiteralPath $root) {
  Get-ChildItem -LiteralPath $root -Force -ErrorAction SilentlyContinue | Where-Object { $_.Name -ne 'data' } |
    ForEach-Object { $lines.Add(("{0}  {1}  {2}" -f $_.LastWriteTime.ToString('s'), $(if ($_.PSIsContainer) { '<DIR>' } else { $_.Length }), $_.Name)) }
}

Section 'DyeMasterPro processes now'
Get-Process -Name DyeMasterPro -ErrorAction SilentlyContinue | ForEach-Object { $lines.Add("PID $($_.Id) started $($_.StartTime) path $($_.Path)") }

Section 'Windows Application errors for DyeMasterPro (last 10)'
try {
  Get-WinEvent -FilterHashtable @{ LogName = 'Application'; ProviderName = 'Application Error' } -MaxEvents 200 -ErrorAction Stop |
    Where-Object { $_.Message -match 'DyeMasterPro' } | Select-Object -First 10 |
    ForEach-Object { $lines.Add($_.TimeCreated.ToString('s') + ' ' + ($_.Message -replace '\s+', ' ')) }
} catch { $lines.Add('(none or not readable)') }

Section 'Microsoft Defender detections (empty if another antivirus is active)'
try { Get-MpThreatDetection -ErrorAction Stop | Select-Object -Last 5 | ForEach-Object { $lines.Add(($_ | Format-List | Out-String)) } } catch { $lines.Add('(not available)') }

} catch {
  $lines.Add('SCRIPT ERROR: ' + ($_ | Out-String))
  Write-Host ('SCRIPT ERROR: ' + ($_ | Out-String)) -ForegroundColor Red
}
try { $lines | Set-Content -LiteralPath $out -Encoding UTF8; Write-Host "Saved: $out" } catch { Write-Host ('Could not write ' + $out + ': ' + $_) -ForegroundColor Red }
