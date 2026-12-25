"""Bounded Windows investigation and evidence-based, approval-gated maintenance."""
import json
import os
import re
import subprocess
from pathlib import Path

TOPICS = {
    'microphone': r'\b(mic|microphone|voice recognition|speech recognition|voice input)\b',
    'audio': r'\b(audio|speaker[s]?|sound|headphone[s]?)\b',
    'camera': r'\b(camera|webcam)\b',
    'bluetooth': r'\bbluetooth\b',
    'network': r'\b(wi[ -]?fi|internet|network|dns)\b',
    'update': r'\b(windows update|updates)\b',
    'drivers': r'\bdriver[s]?\b',
    'performance': r'\b(slow|lag|lagging|overheating|battery|ram|performance|freezing|crash|gpu)\b',
}
ISSUE = r'\b(fix|repair|diagnose|troubleshoot|issue[s]?|problem[s]?|not working|isn.t working|doesn.t work|not detecting|not detected|not connecting|no sound|no audio|slow|lagging|overheating|fails?|failed|broken|check|test|investigate)\b'
SERVICES = {'microphone': ('Audiosrv','AudioEndpointBuilder'), 'audio': ('Audiosrv','AudioEndpointBuilder'), 'bluetooth': ('bthserv',), 'network': ('WlanSvc',), 'update': ('wuauserv','BITS')}
CLASSES = {'microphone': ('AudioEndpoint','MEDIA'), 'audio': ('AudioEndpoint','MEDIA'), 'camera': ('Camera','Image'), 'bluetooth': ('Bluetooth',), 'network': ('Net',)}
# Commands are authored here, never supplied by a model or user.
def ps(script):
    if os.name != 'nt':
        return {'ok':False,'error':'Windows is required.'}
    exe = Path(os.environ.get('SystemRoot', r'C:\Windows')) / 'System32/WindowsPowerShell/v1.0/powershell.exe'
    try:
        p = subprocess.run([str(exe), '-NoProfile','-NonInteractive','-Command', '$ErrorActionPreference="Stop"; '+script], capture_output=True, text=True, errors='replace', timeout=25)
        if p.returncode: return {'ok':False,'error':(p.stderr or 'PowerShell failed')[:400]}
        return {'ok':True,'data':json.loads(p.stdout) if p.stdout.strip() else []}
    except (OSError, ValueError, subprocess.TimeoutExpired) as e:
        return {'ok':False,'error':type(e).__name__}

def route(text):
    s=text.lower()
    if not re.search(ISSUE,s) and 'what is wrong with my laptop' not in s: return None
    if re.search(r'\b(stop everything|emergency stop|keyboard backlight|keyboard lighting|keyboard light)\b',s): return None
    if re.search(r'\b(exact|error codes?|which applications|which apps)\b',s): return None
    if re.search(r'\b(all issues|all problems|check everything|what is wrong with my laptop|fix my laptop|fix everything)\b',s): return 'all'
    found=[k for k,v in TOPICS.items() if re.search(v,s)]
    if len(found)>1: return 'all'
    return found[0] if found else None

def service_state(name):
    assert name in {x for v in SERVICES.values() for x in v}
    return ps(f"Get-Service -Name '{name}' | Select-Object Name,@{{n='Status';e={{$_.Status.ToString()}}}},@{{n='StartType';e={{$_.StartType.ToString()}}}} | ConvertTo-Json -Compress")

def candidate(topic,name,result):
    # Demand actual stopped evidence; trigger-start services are not assumed broken.
    d=result.get('data') or {}
    return topic in ('microphone','audio') and name in SERVICES[topic] and result.get('ok') and isinstance(d,dict) and d.get('Status')=='Stopped' and d.get('StartType')=='Automatic'

def start_audio_service(name):
    from core.state import emergency_stop
    if emergency_stop.is_active(): return {'ok':False,'error':'Emergency Stop active'}
    if name not in SERVICES['audio']: return {'ok':False,'error':'Unsupported service'}
    before=service_state(name)
    if not candidate('audio',name,before): return {'ok':False,'error':'Evidence changed; no action taken.'}
    # No automatic elevation. Windows enforces the caller's actual permissions.
    result=ps(f"Start-Service -Name '{name}'; Get-Service -Name '{name}' | Select-Object Name,@{{n='Status';e={{$_.Status.ToString()}}}} | ConvertTo-Json -Compress")
    after=service_state(name)
    verified=bool(result.get('ok') and after.get('ok') and isinstance(after.get('data'),dict) and after['data'].get('Status')=='Running')
    return {'ok':verified,'before':before,'after':after,'message':'Service running; microphone/audio functionality still needs a user input test.' if verified else 'Service start not verified. Windows may require administrator authorization; no automatic elevation attempted.'}

def investigate(topic, repair=False):
    from core.state import emergency_stop
    from core.permissions import permission_manager
    if topic not in (*TOPICS,'all'): return {'ok':False,'error':'Unsupported diagnostic category'}
    if emergency_stop.is_active(): return {'ok':False,'error':'Emergency Stop active'}
    topics=list(TOPICS) if topic=='all' else [topic]
    evidence={}; findings=[]; requests=[]; seen=set()
    for t in topics:
        if emergency_stop.is_active(): return {'ok':False,'error':'Investigation stopped','evidence':evidence}
        if t in CLASSES:
            classes=','.join("'"+x+"'" for x in CLASSES[t])
            evidence[t+'_devices']=ps(f"@(Get-PnpDevice -PresentOnly -Class {classes} | Select-Object Status,Class,FriendlyName,Problem) | ConvertTo-Json -Compress")
        for name in SERVICES.get(t,()):
            if name in seen: continue
            seen.add(name); r=service_state(name); evidence[name]=r
            if candidate(t,name,r):
                findings.append(f'{name} is stopped despite automatic startup. Starting it may restore audio service functionality.')
                if repair and not emergency_stop.is_active():
                    req=permission_manager.request_approval(action_name='start_audio_service',level=4,risk='confirm',summary=f'Start stopped Windows audio service {name}; then recheck service status. No automatic elevation.',params={'service':name},executor_fn=lambda n=name:start_audio_service(n))
                    requests.append(req)
        if t in ('microphone','camera'):
            cap='microphone' if t=='microphone' else 'webcam'
            evidence[t+'_privacy']=ps(f"$p='HKCU:\\Software\\Microsoft\\Windows\\CurrentVersion\\CapabilityAccessManager\\ConsentStore\\{cap}'; if(Test-Path $p) {{ Get-ItemProperty $p | Select-Object Value | ConvertTo-Json -Compress }} else {{ '{{\"Value\":\"Unknown\"}}' }}")
            findings.append('Camera: open Camera Doctor and select Start camera, then Run live test. Device presence is not proof of working video. Windows Hello compatibility is separate.' if t=='camera' else 'Microphone: device presence and user consent registry are not proof of live capture. Test microphone input; app-specific permissions and physical mute may still matter.')
        if t=='drivers':
            evidence[t]=ps("@(Get-CimInstance Win32_PnPEntity | Where-Object {$_.ConfigManagerErrorCode -ne 0} | Select-Object -First 30 Name,ConfigManagerErrorCode) | ConvertTo-Json -Compress")
        if t=='update':
            evidence[t]=ps("@(Get-WinEvent -FilterHashtable @{LogName='System';ProviderName='Microsoft-Windows-WindowsUpdateClient';Level=2;StartTime=(Get-Date).AddDays(-7)} -MaxEvents 10 -ErrorAction SilentlyContinue | Select-Object Id,TimeCreated,Message) | ConvertTo-Json -Compress")
        if t=='network':
            from modules.wifi_sense import wifi_sense
            try: evidence[t]={'ok':True,'data':wifi_sense.diagnostics()}
            except Exception: evidence[t]={'ok':False,'error':'Network diagnostic failed'}
        if t=='performance':
            from modules.performance import performance_monitor
            try: evidence[t]={'ok':True,'data':performance_monitor.snapshot(include_battery_health=True,include_top_processes=True)}
            except Exception: evidence[t]={'ok':False,'error':'Performance diagnostic failed'}
    return {'ok':any(r.get('ok') for r in evidence.values()),'evidence':evidence,'findings':findings,'approvals':requests,'message':'Investigation completed, not a verified repair. No unsupported repairs were attempted.'}

def format_report(out):
    lines=[out.get('message','Investigation incomplete.')]
    for name,r in out.get('evidence',{}).items():
        lines.append(f"{name}: {json.dumps(r.get('data'),ensure_ascii=False,default=str)[:2500] if r.get('ok') else 'Unavailable: '+str(r.get('error'))}")
    lines.extend(out.get('findings',[]))
    for req in out.get('approvals',[]): lines.append('Approval required in Administrator Permissions: '+req['summary'])
    if not out.get('approvals'): lines.append('No automatic repair was justified or supported by these checks. No settings were changed.')
    return '\n\n'.join(lines)
