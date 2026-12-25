"""Fixed read-only Windows queries; no user input interpolated into PowerShell."""
import json, subprocess, platform
import psutil

def query(script):
    if platform.system()!='Windows': return {'ok':False,'error':'This diagnostic requires Windows.'}
    try:
        p=subprocess.run(['powershell.exe','-NoProfile','-NonInteractive','-Command',script],capture_output=True,text=True,timeout=35)
        if p.returncode: return {'ok':False,'error':'Windows diagnostic failed or access was denied.'}
        data=json.loads(p.stdout.strip() or '[]'); return {'ok':True,'items':data if isinstance(data,list) else [data]}
    except (OSError,ValueError,subprocess.TimeoutExpired): return {'ok':False,'error':'Windows diagnostic unavailable or timed out.'}

def update_errors():
    return query("$ErrorActionPreference='Stop'; $e=@(Get-WinEvent -FilterHashtable @{LogName='System';ProviderName='Microsoft-Windows-WindowsUpdateClient';Level=2;StartTime=(Get-Date).AddDays(-7)} -MaxEvents 15 -ErrorAction SilentlyContinue); ConvertTo-Json -InputObject @($e | ForEach-Object { [pscustomobject]@{id=$_.Id;time=$_.TimeCreated.ToString('o');message=$_.Message;codes=@([regex]::Matches([string]$_.Message,'0x[0-9a-fA-F]{8}') | ForEach-Object {$_.Value})} }) -Depth 4 -Compress")

def driver_problems():
    return query("$ErrorActionPreference='Stop'; ConvertTo-Json -InputObject @(Get-CimInstance Win32_PnPEntity | Where-Object {$_.ConfigManagerErrorCode -ne 0} | Select-Object Name,ConfigManagerErrorCode,Status) -Compress")

def network_processes():
    try:
        counts={}
        for c in psutil.net_connections(kind='inet'):
            if not c.pid or not c.raddr: continue
            counts[c.pid]=counts.get(c.pid,0)+1
        items=[]
        for pid,n in sorted(counts.items(),key=lambda x:-x[1])[:25]:
            try: name=psutil.Process(pid).name()
            except (psutil.NoSuchProcess,psutil.AccessDenied): name='Unavailable'
            items.append({'pid':pid,'name':name,'connections':n})
        return {'ok':True,'items':items,'note':'Remote socket connections, not measured internet bandwidth. Some processes may be inaccessible.'}
    except (OSError,psutil.Error): return {'ok':False,'error':'Network process information unavailable.'}
