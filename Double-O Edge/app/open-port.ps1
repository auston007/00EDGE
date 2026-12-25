# Double-O Edge: lets other devices on your home network reach the panel (port 8777, your own network only).
# Without -Check it needs administrator rights (Windows shows a Yes/No question) and does two things:
#   1. adds an allow rule for port 8777 (home network only)
#   2. removes any Windows "Block" rule for the helper's Python (Windows makes one if its first question was cancelled;
#      a Block rule beats every allow rule)
# With -Check it only looks and prints one line of JSON.
param([switch]$Check, [string]$Exe = "")
$ErrorActionPreference = "SilentlyContinue"
$exes = @()
foreach ($e in ($Exe -split ";")) { if ($e) { $exes += $e; $exes += (Join-Path (Split-Path $e) "python.exe"); $exes += (Join-Path (Split-Path $e) "pythonw.exe") } }
$venv = Join-Path $env:LOCALAPPDATA "Double-O Edge\venv"
foreach ($n in "python.exe", "pythonw.exe") { $exes += (Join-Path "$venv\Scripts" $n) }
$cfg = Join-Path $venv "pyvenv.cfg"
if (Test-Path $cfg) {
  foreach ($line in Get-Content $cfg) {
    if ($line -match '^\s*home\s*=\s*(.+?)\s*$') { foreach ($n in "python.exe", "pythonw.exe") { $exes += (Join-Path $Matches[1] $n) } }
  }
}
$exes = @($exes | Where-Object { $_ } | Select-Object -Unique)

# Windows names the rule it makes when a question is cancelled "python.exe" (or "pythonw.exe"), pointing at whichever Python
# it saw. Match by program file name as well as by the exact paths above, so it is found wherever Python is installed.
function Test-IsPython($prog) {
  if (-not $prog) { return $false }
  if ($exes -contains $prog) { return $true }
  $leaf = Split-Path $prog -Leaf
  return ($leaf -ieq "python.exe" -or $leaf -ieq "pythonw.exe")
}
function Get-PythonBlocks {
  @(Get-NetFirewallApplicationFilter | Where-Object { Test-IsPython $_.Program } | Get-NetFirewallRule |
    Where-Object { $_.Direction -eq "Inbound" -and $_.Action -eq "Block" })
}

if ($Check) {
  $blocks = @(Get-PythonBlocks | Where-Object { $_.Enabled -eq "True" }).Count
  $all = @(Get-NetFirewallProfile -All | Where-Object { $_.AllowInboundRules -eq "False" } | ForEach-Object { $_.Name })
  $av = @(Get-CimInstance -Namespace "root/SecurityCenter2" -ClassName AntiVirusProduct | ForEach-Object { $_.displayName })
  $o = @{ blocks = $blocks; blockAll = $all; av = $av }
  Write-Output (ConvertTo-Json -Compress -InputObject $o)
  exit 0
}

Write-Host "Double-O Edge: letting your home network in..."
netsh advfirewall firewall delete rule name="Double-O Edge tablet" | Out-Null
netsh advfirewall firewall add rule name="Double-O Edge tablet" dir=in action=allow protocol=TCP localport=8777 profile=any remoteip=localsubnet | Out-Null
$gone = 0
foreach ($r in (Get-PythonBlocks)) { Write-Host ("Removing block rule: " + $r.DisplayName); $r | Remove-NetFirewallRule; $gone++ }
if ($gone -gt 0) { Write-Host "Removed $gone Windows block rule(s) for Python." }
Write-Host ""
Write-Host "Done. You can close this window."
