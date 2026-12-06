param([Parameter(Mandatory=$true)][string]$Stage)
$ErrorActionPreference = 'Stop'
try {
  $journal = 'C:\U\_update_transaction.json'
  if (!(Test-Path -LiteralPath $journal)) { exit 2 }
  $data = $null
  for ($i = 0; $i -lt 3 -and $null -eq $data; $i++) {
    try { $data = Get-Content -LiteralPath $journal -Raw | ConvertFrom-Json } catch { Start-Sleep -Milliseconds 300 }
  }
  if ($null -eq $data) { exit 3 }
  $data | Add-Member -NotePropertyName stage -NotePropertyValue $Stage -Force
  $data | Add-Member -NotePropertyName updated_at -NotePropertyValue ([DateTime]::UtcNow.ToString("o")) -Force
  $tmp = "$journal.tmp"
  $data | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath $tmp -Encoding UTF8
  Move-Item -LiteralPath $tmp -Destination $journal -Force
  $root = Split-Path -Parent $journal
  try {
    $log = Join-Path (Join-Path $root 'logs') 'updater.log'
    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $log) | Out-Null
    Add-Content -LiteralPath $log -Value ("[" + [DateTime]::UtcNow.ToString("o") + "] stage=" + $Stage)
  } catch { }
  if (@('confirmed','rolled_back','aborted','recovery_failed') -contains $Stage) {
    Remove-Item -LiteralPath (Join-Path $root '_update_recovery.lock') -Force -ErrorAction SilentlyContinue
  }
  if (@('confirmed','rolled_back','aborted') -contains $Stage) {
    Remove-Item -LiteralPath (Join-Path $root '_update_transaction.lock') -Force -ErrorAction SilentlyContinue
  }
  exit 0
} catch {
  exit 4
}
