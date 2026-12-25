from core.intent_guard import explicit_plan, allowed_steps
from core.verifier import verify_execution

def test_wrong_target():
    text='turn of my keyboard backlight'
    assert explicit_plan(text)['steps']==[]
    assert not allowed_steps(text,[{'tool':'set_volume','args':{'level_pct':0}}])

def test_multi_app():
    assert len(explicit_plan('Open Calculator and Notepad.')['steps'])==2

def test_specific_queries():
    for text,tool in [('Find the exact error codes of my Windows Update failures.','windows_update_errors'),('Check which applications are using my internet.','network_processes'),('Check whether my Windows drivers have any problems.','driver_problems')]:
        assert explicit_plan(text)['steps'][0]['tool']==tool

def test_volume():
    assert explicit_plan('Set my speaker volume to 40%.')['steps'][0]['args']['level_pct']==40

def test_no_model_repairs():
    assert not allowed_steps('hello',[{'tool':'run_repair_workflow','args':{}}])

def test_nested_approval():
    assert verify_execution({'steps':[{}]},[{'output':{'requires_approval':True,'approval_request':{'id':'x'}}}])['status']=='awaiting_approval'
