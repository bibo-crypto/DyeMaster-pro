param([Parameter(Mandatory=$true)][string]$InstallDir)
$root = [IO.Path]::GetFullPath($InstallDir).TrimEnd('\') + '\'
foreach ($proc in Get-Process -ErrorAction SilentlyContinue) {
  if ($proc.Id -eq $PID) { continue }
  $exe = $null
  try { $exe = $proc.Path } catch { }
  if ($exe -and $exe.StartsWith($root, [StringComparison]::OrdinalIgnoreCase)) {
    try { Stop-Process -Id $proc.Id -Force -ErrorAction Stop } catch { }
  }
}
Start-Sleep -Milliseconds 500
exit 0
