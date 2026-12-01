# CAU post-update health gate (issue #24): runs on a node after it was patched, rebooted and
# resumed. The node is Up again, every guest Online, the CSV online, and its build is recorded.
# A failure stops the run before the next node.
$ErrorActionPreference = 'Stop'
$log = 'C:\ProgramData\CAU\gates.log'
$fail = @()
$deadline = (Get-Date).AddMinutes(10) # the guests may still be failing back
do {
    $fail = @()
    $fail += Get-ClusterNode | Where-Object State -ne 'Up' | ForEach-Object { "node $($_.Name) is $($_.State)" }
    $fail += Get-ClusterGroup | Where-Object GroupType -eq 'VirtualMachine' | Where-Object State -ne 'Online' |
        ForEach-Object { "guest $($_.Name) is $($_.State)" }
    $fail += Get-ClusterSharedVolume | Where-Object State -ne 'Online' | ForEach-Object { "CSV $($_.Name) is $($_.State)" }
    if (-not $fail) { break }
    Start-Sleep -Seconds 15
} while ((Get-Date) -lt $deadline)
$cv = Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion'
$line = "$(Get-Date -Format o) post $env:COMPUTERNAME build $($cv.CurrentBuild).$($cv.UBR) " +
    $(if ($fail) { 'FAIL ' + ($fail -join '; ') } else { 'OK' })
Add-Content -Path $log -Value $line
if ($fail) { throw $line }
