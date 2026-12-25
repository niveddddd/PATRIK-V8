[CmdletBinding()]
param([ValidateSet('install','start','stop','restart','status','uninstall')][string]$Action='status')
$ErrorActionPreference='Stop'
$account=[Security.Principal.WindowsIdentity]::GetCurrent()
$name="PATRIK Desktop $($account.User.Value)"
$data=Join-Path $env:LOCALAPPDATA 'PATRIK-AI'
$exe=Join-Path $data 'venv312\Scripts\pythonw.exe'
$signal=Join-Path $data 'session.pid'
function Stop-PatrikSession {
    if(Test-Path -LiteralPath $signal) {
        $number=[int](Get-Content -LiteralPath $signal -Raw)
        $process=Get-Process -Id $number -ErrorAction SilentlyContinue
        if ($process -and $process.ProcessName -eq 'python') {
            Set-Content -LiteralPath (Join-Path $data "stop-$number") -Value 'stop'
            if (!$process.WaitForExit(25000)) {throw 'Agent did not exit gracefully. Check background.log.'}
            Start-Sleep -Seconds 2
        }
    } elseif(Get-NetTCPConnection -LocalPort 8766 -State Listen -ErrorAction SilentlyContinue) {
        throw 'An older server is running. Use Quit PATRIK AI from its tray icon first.'
    }
}
if ($Action -eq 'install') {
    if (!(Test-Path $exe)) {throw 'Install dependencies with install.ps1 first.'}
    $run=New-ScheduledTaskAction -Execute $exe -Argument ('"'+$PSScriptRoot+'\supervisor.py"') -WorkingDirectory $PSScriptRoot
    $trigger=New-ScheduledTaskTrigger -AtLogOn -User $account.Name
    $opts=New-ScheduledTaskSettingsSet -RestartCount 5 -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable
    $principal=New-ScheduledTaskPrincipal -UserId $account.Name -LogonType Interactive -RunLevel Limited
    Register-ScheduledTask -TaskName $name -Trigger $trigger -Settings $opts -Action $run -Principal $principal -Force | Out-Null
}
if ($Action -in 'stop','restart','uninstall') {Stop-PatrikSession}
if ($Action -eq 'uninstall') {
    Unregister-ScheduledTask -TaskName $name -Confirm:$false
    return
}
if ($Action -in 'start','restart') {Start-ScheduledTask -TaskName $name}
Get-ScheduledTask -TaskName $name | Select-Object TaskName,State
