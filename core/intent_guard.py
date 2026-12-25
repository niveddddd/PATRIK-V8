"""Conservative execution policy: only explicit, narrowly parsed commands may mutate state."""
import re

def explicit_plan(text):
    s = re.sub(r'\s+', ' ', text.lower().strip()).rstrip('.?!')
    s = re.sub(r'^(hey patrik[, ]+|please )', '', s)
    def plan(tool=None, args=None, reply='', agent='Windows Operator'):
        return {'agent':agent,'objective':'Handle explicit request','steps':[{'tool':tool,'args':args or {}}] if tool else [],'direct_reply':reply}
    if re.search(r'\b(keyboard backlight|keyboard light|keyboard lighting)\b',s):
        return plan(reply='Keyboard lighting control is not supported by this build. On most Lenovo LOQ models, press Fn + Space to cycle lighting. No settings were changed.')
    if re.fullmatch(r'(?:turn (?:on|off) (?:my )?gpu|gpu (?:on|off)|enable (?:my )?gpu|disable (?:my )?gpu)',s):
        return plan(reply='GPU mode switching is not supported by this build. Use Lenovo Vantage for supported graphics modes. No settings were changed.')
    if re.fullmatch(r'(?:test|check) (?:my )?(?:camera|webcam) (?:input|signal|video|capture|feed)', s) or re.fullmatch(r'test (?:my )?(?:camera|webcam)', s):
        return plan(reply='Open Camera Doctor in the sidebar, select Start camera, allow access, then Run live test. Live video requires your explicit permission. No settings were changed.',agent='System Doctor')
    if re.fullmatch(r'(?:test|check) (?:my )?(?:microphone|mic) (?:input|signal|level|capture)', s):
        return plan('engineer_plus',{'topic':'microphone_test'},agent='System Doctor')
    if re.search(r'windows update',s) and re.search(r'error|fail|code',s):
        return plan('windows_update_errors',agent='System Doctor')
    if re.search(r'\bdrivers?\b',s) and re.search(r'check|problem|diagnos|error',s):
        return plan('driver_problems',agent='System Doctor')
    if re.search(r'applications|apps|processes',s) and re.search(r'internet|network|bandwidth',s):
        return plan('network_processes',agent='Network Agent')
    extra = {'usb':r'\b(usb|usb device)\b','crashes':r'\b(crash analyzer|application crashes|blue screen)\b','boot':r'\b(startup apps|boot optimizer|slow startup)\b','storage':r'\b(ssd health|disk health|storage intelligence)\b','software':r'\b(installed software|software inventory)\b','history':r'\b(health history|health trends|predictive maintenance|autopilot status)\b','research':r'\b(official repair resources|research resources)\b','capabilities':r'\b(engineer capabilities)\b'}
    for topic, pattern in extra.items():
        if re.search(pattern,s): return plan('engineer_plus',{'topic':topic},agent='System Doctor')
    mprofile=re.fullmatch(r'(?:recommend |show )?(gaming|developer|battery|ai|cinema|smart) (?:mode|profile)',s)
    if mprofile: return plan('engineer_plus',{'topic':mprofile[1]},agent='System Doctor')
    from modules.autonomous_engineer import route
    topic = route(s)
    if topic:
        repair = bool(re.search(r'\b(fix|repair)\b', s)) and not bool(re.search(r'\b(do not|don.t|without|plan|only|never)\b', s))
        return plan('autonomous_investigation', {'topic':topic,'repair':repair}, agent='System Doctor')
    m=re.fullmatch(r'(?:open|launch|start) ([a-z0-9 ._-]+(?:, [a-z0-9 ._-]+)*)',s)
    if m:
        names=re.split(r'\s+and\s+|,\s*',m[1]); names=[n.strip() for n in names]
        allowed={'calculator','notepad','chrome','edge','explorer','paint','settings','task manager','vscode','code'}
        if all(n in allowed for n in names) and len(names)<=6:
            p=plan(); p['steps']=[{'tool':'launch_app','args':{'app_name':n}} for n in names]; return p
        return plan(reply='I cannot safely identify every requested application. Open it manually or use the Windows Operator dashboard.')
    m=re.fullmatch(r'(?:set |change )?(?:my )?(?:speaker )?volume (?:to )?(\d{1,3})\s*%?',s)
    if m and int(m[1])<=100: return plan('set_volume',{'level_pct':int(m[1])})
    return None

READ_ONLY={'get_system_performance','get_battery_health','investigate_system_health','run_windows_diagnostics','diagnose_network','security_overview','list_running_apps','windows_update_errors','driver_problems','network_processes'}

def allowed_steps(text, steps, deterministic=False):
    """No model-generated mutations. Explicit parser must match exact tool and args."""
    p=explicit_plan(text)
    if p is not None:
        return all(any(x.get('tool')==y.get('tool') and x.get('args',{})==y.get('args',{}) for y in p['steps']) for x in steps)
    if deterministic:
        # Existing language and emergency commands remain available only through router.
        return all(x.get('tool') in READ_ONLY or x.get('tool') in {'set_language_preference','trigger_emergency_stop'} for x in steps)
    return all(x.get('tool') in READ_ONLY for x in steps)
