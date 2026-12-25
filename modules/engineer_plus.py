"""Local, bounded maintenance telemetry and evidence-based recommendations."""
import time, sqlite3, threading, shutil, os
from contextlib import closing
from pathlib import Path
from modules.autonomous_engineer import ps

PROBES = {
 'usb': "@(Get-PnpDevice -PresentOnly -Class USB | Select-Object Status,FriendlyName,Problem) | ConvertTo-Json -Compress",
 'crashes': "@(Get-WinEvent -FilterHashtable @{LogName='Application';Level=2;StartTime=(Get-Date).AddDays(-7)} -MaxEvents 15 -ErrorAction SilentlyContinue | Select-Object Id,ProviderName,TimeCreated,Message) | ConvertTo-Json -Compress",
 'boot': "@(Get-CimInstance Win32_StartupCommand | Select-Object Name,Location) | ConvertTo-Json -Compress",
 'storage': "@(Get-PhysicalDisk | Select-Object FriendlyName,HealthStatus,OperationalStatus,Size) | ConvertTo-Json -Compress",
 'software': "@(Get-ItemProperty 'HKLM:\\Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\*','HKLM:\\Software\\WOW6432Node\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\*' -ErrorAction SilentlyContinue | Where-Object DisplayName | Select-Object -First 100 DisplayName,DisplayVersion) | ConvertTo-Json -Compress",
}
PROFILES = {'gaming':'Use supported Lenovo performance mode while plugged in; inspect GPU load and close only apps you approve.', 'developer':'Keep editor and required services running; unload idle AI models manually if RAM is constrained.', 'battery':'Use Windows Energy Saver and reduce display brightness as appropriate.', 'ai':'Check Ollama model allocation and avoid loading multiple models.', 'cinema':'Use supported display and audio preferences; no automatic changes.', 'smart':'Choose a profile based on your current workload; no automatic settings changes.'}
LINKS={'microphone':'https://support.microsoft.com/windows','audio':'https://support.microsoft.com/windows','network':'https://support.microsoft.com/windows','drivers':'https://pcsupport.lenovo.com/','gpu':'https://www.nvidia.com/en-us/drivers/','windows':'https://support.microsoft.com/windows'}

def db():
    from config import DATA_DIR
    c=sqlite3.connect(DATA_DIR/'engineer_history.sqlite',timeout=5)
    c.execute('CREATE TABLE IF NOT EXISTS samples (ts REAL PRIMARY KEY, cpu REAL, ram REAL, free REAL, battery REAL, plugged INTEGER)')
    return c

def sample():
    import psutil
    b=psutil.sensors_battery(); root=Path(os.environ.get('SystemDrive','C:')+'\\') if os.name=='nt' else Path('/')
    return (time.time(),psutil.cpu_percent(interval=.2),psutil.virtual_memory().percent,shutil.disk_usage(root).free/2**30,b.percent if b else None,int(b.power_plugged) if b else None)

def record(row):
    with closing(db()) as c, c:
        c.execute('INSERT OR REPLACE INTO samples VALUES (?,?,?,?,?,?)',row)
        c.execute('DELETE FROM samples WHERE ts < ?', (time.time()-30*86400,))

def alerts(rows):
    if len(rows)<3: return []
    return [label for idx,limit,high,label in [(1,90,True,'Sustained high CPU usage'),(2,90,True,'Sustained high RAM usage'),(3,15,False,'Low system disk free space')] if all(r[idx] is not None and (r[idx]>=limit if high else r[idx]<=limit) for r in rows[-3:])]

def history():
    with closing(db()) as c: rows=c.execute('SELECT * FROM samples ORDER BY ts DESC LIMIT 60').fetchall()[::-1]
    return {'ok':True,'samples':len(rows),'latest':rows[-1] if rows else None,'alerts':alerts(rows),'columns':['unix_time','cpu_pct','ram_pct','free_gib','battery_pct','plugged'],'note':'Observed trends only; not a prediction of hardware failure.'}

_stop=threading.Event(); _thread=None

def start_monitor():
    global _thread
    if _thread and _thread.is_alive(): return
    _stop.clear()
    def loop():
        last=set()
        while not _stop.is_set():
            try:
                from core.state import emergency_stop
                if not emergency_stop.is_active():
                    record(sample()); current=set(history()['alerts'])
                    from modules.notifications import notifications
                    for msg in current-last: notifications.send('PATRIK health monitor',msg,'warning','engineer')
                    last=current
            except Exception:
                from core.logger import logger
                logger.warning('Engineer monitoring sample unavailable')
            _stop.wait(60)
    _thread=threading.Thread(target=loop,daemon=True); _thread.start()

def stop_monitor():
    _stop.set()

def run(topic):
    from core.state import emergency_stop
    if emergency_stop.is_active(): return {'ok':False,'error':'Emergency Stop active'}
    if topic in PROBES: return ps(PROBES[topic])
    if topic=='history': return history()
    if topic=='microphone_test':
        from modules.microphone_test import test_microphone
        return test_microphone()
    if topic in PROFILES: return {'ok':True,'profile':topic,'recommendation':PROFILES[topic],'settings_changed':False}
    if topic=='research': return {'ok':True,'official_resources':LINKS,'note':'Reference links only; no online research performed.'}
    if topic=='capabilities': return {'ok':True,'diagnostics':list(PROBES),'profiles':list(PROFILES),'automatic_repairs':'Not enabled; existing audio repair approval flow only','remote':'Disabled'}
    return {'ok':False,'error':'Unsupported capability'}
