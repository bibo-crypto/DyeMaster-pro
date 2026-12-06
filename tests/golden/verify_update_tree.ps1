param([Parameter(Mandatory=$true)][string]$Source, [Parameter(Mandatory=$true)][string]$Backup, [string]$ManifestPath, [string]$DiagnosticsPath, [switch]$RequireManifest)
$ErrorActionPreference = 'Stop'
function Normalize([string]$Relative) { return $Relative.Replace('/','\').ToLowerInvariant() }
function Protected([string]$Relative) {
  $parts = $Relative -split '[\\/]'
  if (@('data','backups','logs','exports','settings','userdata','user_data') -contains $parts[0].ToLowerInvariant()) { return $true }
  $lower = $Relative.ToLowerInvariant()
  return $lower.EndsWith('.db') -or $lower.EndsWith('.sqlite') -or $lower.EndsWith('.sqlite3')
}
function FileSha256([string]$Path) {
  $stream = [System.IO.File]::OpenRead($Path)
  try {
    $sha = [System.Security.Cryptography.SHA256]::Create()
    try {
      return ([BitConverter]::ToString($sha.ComputeHash($stream))).Replace('-', '').ToLowerInvariant()
    } finally {
      $sha.Dispose()
    }
  } finally {
    $stream.Dispose()
  }
}
function Manifest([string]$Root) {
  $result = @{}
  $rootFull = (Get-Item -LiteralPath (Resolve-Path -LiteralPath $Root).ProviderPath -Force).FullName.TrimEnd('\')
  Get-ChildItem -LiteralPath $rootFull -File -Recurse -Force | ForEach-Object {
    $relative = $_.FullName.Substring($rootFull.Length).TrimStart([char[]]"\/")
    if (!(Protected $relative) -and $_.Name -ne '_backup_manifest.json') {
      $result[(Normalize $relative)] = FileSha256 $_.FullName
    }
  }
  return $result
}
try {
  $sourceManifest = Manifest $Source
  $backupManifest = Manifest $Backup
  if ($ManifestPath) {
    if (Test-Path -LiteralPath $ManifestPath) {
      $expected = Get-Content -LiteralPath $ManifestPath -Raw | ConvertFrom-Json
      $expectedMap = @{}
      foreach ($prop in $expected.PSObject.Properties) { $expectedMap[(Normalize $prop.Name)] = [string]$prop.Value }
      if ($expectedMap.Count -ne $sourceManifest.Count -or $expectedMap.Count -eq 0) { exit 1 }
      foreach ($key in $expectedMap.Keys) { if (!$sourceManifest.ContainsKey($key) -or $sourceManifest[$key] -ne $expectedMap[$key]) { exit 1 } }
    } elseif ($RequireManifest) {
      exit 1
    } else {
      if ($sourceManifest.Count -eq 0) { exit 1 }
      $sourceManifest | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath $ManifestPath -Encoding UTF8
    }
  }
  $missing = @($sourceManifest.Keys | Where-Object { !$backupManifest.ContainsKey($_) })
  $extra = @($backupManifest.Keys | Where-Object { !$sourceManifest.ContainsKey($_) })
  $different = @($sourceManifest.Keys | Where-Object { $backupManifest.ContainsKey($_) -and $sourceManifest[$_] -ne $backupManifest[$_] })
  if ($DiagnosticsPath -and (($sourceManifest.Count -ne $backupManifest.Count) -or $missing.Count -or $extra.Count -or $different.Count)) {
    @(
      "source=$($sourceManifest.Count) backup=$($backupManifest.Count)",
      "missing=$($missing -join ';')",
      "extra=$($extra -join ';')",
      "different=$($different -join ';')"
    ) | Set-Content -LiteralPath $DiagnosticsPath -Encoding UTF8
  }
  if ($sourceManifest.Count -ne $backupManifest.Count) { exit 1 }
  foreach ($key in $sourceManifest.Keys) { if (!$backupManifest.ContainsKey($key) -or $sourceManifest[$key] -ne $backupManifest[$key]) { exit 1 } }
  exit 0
} catch {
  if ($DiagnosticsPath) { "verify-error=$($_.Exception.Message)" | Set-Content -LiteralPath $DiagnosticsPath -Encoding UTF8 }
  exit 1
}
