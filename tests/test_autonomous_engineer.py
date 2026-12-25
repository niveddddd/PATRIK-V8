from core.intent_guard import explicit_plan, allowed_steps
from modules.autonomous_engineer import candidate, route
from core.verifier import verify_execution

def test_mic():
    p=explicit_plan('fix my mic issue')
    assert p['steps'][0]['args']=={'topic':'microphone','repair':True}
    assert not allowed_steps('fix my mic issue',[{'tool':'set_volume','args':{'level_pct':0}}])
def test_read_only():
    assert explicit_plan('check my microphone')['steps'][0]['args']['repair'] is False
    assert explicit_plan('diagnose microphone without repair')['steps'][0]['args']['repair'] is False
    assert not allowed_steps('hello',[{'tool':'autonomous_investigation','args':{'topic':'audio','repair':True}}])
def test_evidence():
    assert candidate('microphone','Audiosrv',{'ok':True,'data':{'Status':'Stopped','StartType':'Automatic'}})
    assert not candidate('microphone','Audiosrv',{'ok':False,'data':{}})
    assert not candidate('microphone','Audiosrv',{'ok':True,'data':{'Status':'Stopped','StartType':'Manual'}})
def test_pending():
    assert verify_execution({'steps':[{}]},[{'output':{'approvals':[{'id':'x'}]}}])['status']=='awaiting_approval'
def test_general():
    assert route('fix all issues on my laptop')=='all'
    assert route('what is wrong with my laptop')=='all'
    assert route('my camera is not working')=='camera'
