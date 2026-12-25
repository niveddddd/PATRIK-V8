from modules.engineer_plus import alerts, PROBES, PROFILES
from core.intent_guard import explicit_plan, allowed_steps

def test_sustained():
    assert alerts([(0,95,92,10,None,None)]*3)==['Sustained high CPU usage','Sustained high RAM usage','Low system disk free space']
    assert alerts([(0,95,92,10,None,None)])==[]
    assert alerts([(0,20,40,100,None,None)]*3)==[]

def test_routes():
    for cmd,topic in [('check USB','usb'),('check SSD health','storage'),('health history','history'),('gaming mode','gaming'),('installed software','software')]:
        p=explicit_plan(cmd); assert p['steps'][0]['args']=={'topic':topic}
        assert not allowed_steps(cmd,[{'tool':'set_volume','args':{'level_pct':0}}])

def test_probe_allowlist():
    assert all('ConvertTo-Json' in s for s in PROBES.values())
    assert len(PROFILES)==6

def test_microphone_explicit_only():
    from modules.microphone_test import levels
    import struct
    assert levels(b'\x00\x00'*10)==(0.0,0.0)
    r,p=levels(struct.pack('<hh',16384,-16384))
    assert r==p==0.5
    cmd='test my microphone input'
    assert explicit_plan(cmd)['steps'][0]['args']=={'topic':'microphone_test'}
    assert not allowed_steps('hello',[{'tool':'engineer_plus','args':{'topic':'microphone_test'}}])
