"""One-shot local Windows desktop speech recognition; no recording persistence."""
import json
import os
import subprocess
import threading

_capture_lock = threading.Lock()
# Fixed script; no user text interpolated or evaluated.
_SCRIPT = r'''
$ErrorActionPreference='Stop'
Add-Type -AssemblyName System.Speech
$r=$null
try {
  $installed=@([System.Speech.Recognition.SpeechRecognitionEngine]::InstalledRecognizers() | Where-Object {$_.Culture.TwoLetterISOLanguageName -eq 'en'})
  if ($installed.Count -eq 0) { throw 'No offline English desktop speech recognizer installed. Check Windows speech language settings.' }
  $r=New-Object System.Speech.Recognition.SpeechRecognitionEngine($installed[0].Id)
  $r.LoadGrammar((New-Object System.Speech.Recognition.DictationGrammar))
  $r.SetInputToDefaultAudioDevice()
  $r.InitialSilenceTimeout=[TimeSpan]::FromSeconds(6)
  $r.BabbleTimeout=[TimeSpan]::FromSeconds(4)
  $r.EndSilenceTimeout=[TimeSpan]::FromMilliseconds(600)
  $r.EndSilenceTimeoutAmbiguous=[TimeSpan]::FromMilliseconds(1000)
  $result=$r.Recognize([TimeSpan]::FromSeconds(12))
  if ($null -eq $result) { @{ok=$false;error='No speech recognized. Check microphone signal and default input.'} | ConvertTo-Json -Compress }
  else { @{ok=$true;text=$result.Text;confidence=$result.Confidence;engine='Windows desktop speech'} | ConvertTo-Json -Compress }
} catch { @{ok=$false;error=$_.Exception.Message} | ConvertTo-Json -Compress }
finally { if ($null -ne $r) { $r.Dispose() } }
'''


def recognize_windows():
    if os.name != 'nt':
        return {'ok': False, 'error': 'Windows desktop speech requires Windows.'}
    if not _capture_lock.acquire(blocking=False):
        return {'ok': False, 'error': 'A microphone test is already running.'}
    try:
        exe = os.path.join(os.environ.get('SystemRoot', r'C:\Windows'), 'System32', 'WindowsPowerShell', 'v1.0', 'powershell.exe')
        p = subprocess.run([exe, '-NoProfile', '-NonInteractive', '-Command', _SCRIPT], capture_output=True, text=True, timeout=25, creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        if p.returncode:
            return {'ok': False, 'error': 'Windows speech engine could not start: ' + (p.stderr.strip()[:400] or str(p.returncode))}
        result = json.loads(p.stdout.strip())
        if not isinstance(result, dict):
            raise ValueError('Invalid recognition response.')
        return result
    except subprocess.TimeoutExpired:
        return {'ok': False, 'error': 'Speech recognition timed out.'}
    except (OSError, ValueError) as exc:
        return {'ok': False, 'error': 'Windows speech unavailable: ' + str(exc)[:400]}
    finally:
        _capture_lock.release()
