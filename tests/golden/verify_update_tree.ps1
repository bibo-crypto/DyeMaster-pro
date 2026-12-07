param([Parameter(Mandatory=$true)][string]$Source, [Parameter(Mandatory=$true)][string]$Backup, [string]$ManifestPath, [switch]$RequireManifest, [string]$LogPath)
$ErrorActionPreference = 'Stop'
function Log([string]$Message) {
  if ($LogPath) { try { Add-Content -LiteralPath $LogPath -Value ('[verify] ' + $Message) } catch { } }
}
function Fail([string]$Message) { Log $Message; exit 1 }
function Normalize([string]$Relative) { return $Relative.Replace('/','\').ToLowerInvariant() }
function Protected([string]$Relative) {
  $parts = $Relative -split '[\\/]'
  foreach ($part in $parts) { if ($part.ToLowerInvariant() -eq '_update_staging') { return $true } }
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
function Compare-Trees($Left, $Right, [string]$LeftName, [string]$RightName) {
  $missing = @($Left.Keys | Where-Object { !$Right.ContainsKey($_) } | Select-Object -First 5)
  if ($missing.Count -gt 0) { Fail ("$LeftName has files missing from ${RightName}: " + ($missing -join ', ')) }
  $extra = @($Right.Keys | Where-Object { !$Left.ContainsKey($_) } | Select-Object -First 5)
  if ($extra.Count -gt 0) { Fail ("$RightName has extra files not in ${LeftName}: " + ($extra -join ', ')) }
  $different = @($Left.Keys | Where-Object { $Left[$_] -ne $Right[$_] } | Select-Object -First 5)
  if ($different.Count -gt 0) { Fail ("content differs between $LeftName and ${RightName}: " + ($different -join ', ')) }
}
try {
  $sourceManifest = Manifest $Source
  $backupManifest = Manifest $Backup
  if ($ManifestPath) {
    if (Test-Path -LiteralPath $ManifestPath) {
      $expected = Get-Content -LiteralPath $ManifestPath -Raw | ConvertFrom-Json
      $expectedMap = @{}
      foreach ($prop in $expected.PSObject.Properties) { $expectedMap[(Normalize $prop.Name)] = [string]$prop.Value }
      if ($expectedMap.Count -eq 0) { Fail 'the manifest is empty' }
      Compare-Trees $expectedMap $sourceManifest 'manifest' 'source tree'
    } elseif ($RequireManifest) {
      Fail ('required manifest is missing: ' + $ManifestPath)
    } else {
      if ($sourceManifest.Count -eq 0) { Fail 'the source tree has no files to back up' }
      $sourceManifest | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath $ManifestPath -Encoding UTF8
    }
  }
  Compare-Trees $sourceManifest $backupManifest 'source tree' 'backup tree'
  exit 0
} catch {
  Log ('exception: ' + $_.Exception.Message)
  exit 1
}
