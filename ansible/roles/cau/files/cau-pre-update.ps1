# CAU pre-update health gate (issue #24): runs on a node before CAU pauses and drains it.
# Every node Up, every guest Online, the CSV online. A failure here stops the run before any
# guest moves - the same rule as the ring pipeline's gates (enterprise-ad-network-lab #34).
$ErrorActionPreference = 'Stop'
$log = 'C:\ProgramData\CAU\gates.log'
$fail = @()
$fail += Get-ClusterNode | Where-Object State -ne 'Up' | ForEach-Object { "node $($_.Name) is $($_.State)" }
$fail += Get-ClusterGroup | Where-Object GroupType -eq 'VirtualMachine' | Where-Object State -ne 'Online' |
    ForEach-Object { "guest $($_.Name) is $($_.State)" }
$fail += Get-ClusterSharedVolume | Where-Object State -ne 'Online' | ForEach-Object { "CSV $($_.Name) is $($_.State)" }
$line = "$(Get-Date -Format o) pre  $env:COMPUTERNAME " + $(if ($fail) { 'FAIL ' + ($fail -join '; ') } else { 'OK' })
Add-Content -Path $log -Value $line
if ($fail) { throw $line }
