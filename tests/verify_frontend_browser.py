"""Mock API browser smoke tests. Run manually with Python + Playwright + Chromium.
No real Windows or remote actions are executed.
"""
import json
import os
from pathlib import Path
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1] / 'frontend'
BAD = '<img src=x onerror="window.injected=1"> & "quoted" \'name\''
PATH = "C:\\Users\\Test\\O'Brien & Friends"
requests = []
config = dict(ollama_model='qwen2.5:7b-instruct',openrouter_model='test',offline_only=True,whisper_model='tiny',tts_rate=180,doctor_mode='monitoring_only',quiet_hours_enabled=False)
perf = dict(cpu=dict(usage_pct=12,freq_mhz=2400),memory=dict(ram_pct=84,ram_used_gb=13,ram_total_gb=16),gpu=dict(available=True,usage_pct=0,temp_c=45,name=BAD),battery=dict(present=True,percent=80,plugged_in=True),primary_disk=dict(free_gb=200,used_pct=50))
fixtures = {
'/api/auth/me':dict(ok=True,csrf='test-csrf',is_remote=False,active_remote_sessions=0),
'/api/ai/status':dict(active_provider='ollama (test)',agents=[dict(name=BAD,role=BAD)]),
'/api/ai/history':dict(messages=[dict(role='assistant',content=BAD)]),
'/api/permissions/status':dict(pending=[dict(id='request1',action=BAD,summary=BAD,level=3,level_label='Admin',risk='confirm')],history=[]),
'/api/performance/snapshot':perf,
'/api/studio/health':dict(ok=True,samples=3,alerts=[BAD]),
'/api/performance/processes':dict(processes=[dict(pid=12,name=BAD,ram_mb=1,cpu_pct=2,status='running')]),
'/api/doctor/repairs':dict(catalog={'repair1':dict(title=BAD,level=2,risk='confirm',description=BAD)},reports=[]),
'/api/doctor/diagnostics':dict(findings=[dict(severity='warning',problem=BAD,probable_cause=BAD)],evidence={}),
'/api/voice/status':dict(voice=dict(whisper_model='tiny',language='en',mic_muted=False),wake_word=dict(enabled=False,honest_note='test',training_instructions='test'),microphones=[],tts_voices=[]),
'/api/network/diagnostics':dict(wifi=dict(ssid=BAD,signal_pct=80,band='5 GHz',channel=36),internet_ok=True,gateway_test={},internet_test={},dns_ok=True,traffic=dict(rx_kbps=1,tx_kbps=1)),
'/api/windows/apps':dict(installed=[dict(name=BAD)],running=[dict(pid=2,name=BAD,window_title=BAD,ram_mb=1,critical=True),dict(pid=3,name='test',ram_mb=1,critical=False)]),
'/api/windows/settings':dict(volume=dict(available=True,volume_pct=40,muted=False),brightness=dict(available=False)),
'/api/remote/status':dict(tailscale=dict(remote_enabled=True,bind_host='0.0.0.0',tailscale_installed=False,port=8766),devices=[dict(id='dev1',name=BAD,remote_ip='local',revoked=False)]),
'/api/screen/status':dict(approved=False,blocked_by_emergency_stop=False),
'/api/files/browse':dict(ok=True,current_dir=PATH,parent_dir=PATH,entries=[dict(name=BAD,path=PATH,is_dir=True),dict(name=BAD,path=PATH+'\\test.txt',is_dir=False)]),
'/api/dev/workspaces':dict(workspaces=[PATH],history=[]),
'/api/security/overview':{},'/api/schedules':dict(schedules=[dict(id='sched1',name=BAD,cron_or_interval='10m',job_type='test',enabled=True)]),
'/api/memory/overview':{},'/api/notifications':dict(notifications=[dict(priority='warning',title=BAD,message=BAD,created_at='now')]),
'/api/logs':dict(logs=[]),'/api/settings':dict(config=config),'/api/about':dict(version='5.1 UI'),
'/api/auth/local-setup-hint':dict(has_initial_hint=False),
}

def main():
    with sync_playwright() as pw:
        args={'headless':True,'args':['--no-sandbox']}
        if os.environ.get('CHROMIUM_PATH'): args['executable_path']=os.environ['CHROMIUM_PATH']
        browser=pw.chromium.launch(**args)
        page=browser.new_page(viewport={'width':1280,'height':800})
        errors=[]; page.on('pageerror',lambda e:errors.append(str(e)))
        page.on('dialog',lambda d:d.accept())
        def handler(route):
            from urllib.parse import urlsplit
            req=route.request; path=urlsplit(req.url).path
            if path.startswith('/api/'):
                requests.append((path,req.method,req.post_data))
                status=200; d=fixtures.get(path,dict(ok=True))
                if path=='/api/auth/login': status=401;d={'ok':False,'error':'Invalid password'}
                if path=='/api/ai/chat': d={'ok':False,'error':'Simulated operation failure'}
                if path=='/api/windows/volume': status=403;d={'detail':'Simulated permission denial'}
                if path=='/api/auth/password': d={'ok':True}
                route.fulfill(status=status,json=d);return
            f=ROOT/({'/':'index.html','/login':'login.html'}.get(path,path.lstrip('/')))
            if f.is_file(): route.fulfill(path=str(f))
            else: route.fulfill(status=404,body='Not found')
        page.route('**/*',handler)
        if hasattr(page,'route_web_socket'):
            page.route_web_socket('**/ws/**',lambda ws: ws.send(json.dumps({'type':'telemetry','data':{'performance':perf,'emergency_stop':{'active':False},'remote_sessions':0}})))
        page.goto('http://127.0.0.1:8766/')
        page.wait_for_function("document.getElementById('agentsList').textContent.includes('quoted')")
        assert page.locator('#agentsList img').count()==0
        assert page.locator('#page-studio').is_visible()
        page.wait_for_function("document.getElementById('studioHealth').textContent.includes('Recorded samples')")
        assert page.locator('#studioHealth img').count()==0
        page.locator('#studioTheme').select_option('daylight')
        assert page.locator('html').get_attribute('data-theme')=='daylight'
        page.locator('#studioMotion').uncheck()
        assert page.locator('html').get_attribute('data-motion')=='off'
        page.locator('#studioPinSelect').select_option('voice')
        page.get_by_role('button',name='Pin page').click()
        assert 'Voice Assistant' in page.locator('#studioPins').inner_text()
        page.keyboard.press('Control+k')
        page.locator('#studioQuery').fill('Voice Assistant')
        page.locator('#studioQuery').press('Enter')
        assert page.locator('#page-voice').is_visible()
        page.locator('.nav-item[data-page="studio"]').click()
        page.locator('#studioProcessRefresh').click()
        page.wait_for_function("document.getElementById('studioProcesses').textContent.includes('quoted')")
        assert page.locator('#studioProcesses img').count()==0
        pages=page.locator('.nav-item').evaluate_all('(xs)=>xs.map(x=>x.dataset.page)')
        assert len(pages)==len(set(pages))==22 and "camera" in pages
        page.evaluate("""() => {
          window.patrikMotion('mic_level',{rms:1500});
          window.patrikMotion('telemetry',{performance:{cpu:{usage_pct:21},memory:{ram_pct:61}},emergency_stop:{active:false}});
        }""")
        assert page.locator('#liveCPU span').text_content()=='21%'
        assert page.locator('#voiceWave i').last.evaluate("e=>e.style.getPropertyValue('--level')")=='0.5'
        page.emulate_media(reduced_motion="reduce")
        page.wait_for_function("document.documentElement.dataset.quality==='off'")
        page.emulate_media(reduced_motion="no-preference")
        page.evaluate("window.patrikMotion('offline')")
        assert page.locator('#liveCPU span').text_content()=='Offline' 
        for name in pages:
            page.locator(f'.nav-item[data-page="{name}"]').click(); page.wait_for_timeout(80)
            assert page.locator(f'#page-{name}').is_visible(),name
        assert not errors,errors
        assert page.evaluate('window.injected') is None
        page.locator('.nav-item[data-page="windows"]').click()
        page.locator('#installedAppsList button').first.click();page.wait_for_timeout(150)
        assert any(p=='/api/windows/app/launch' and json.loads(body)['app_name']==BAD for p,m,body in requests if body)
        assert page.locator('#btnApplyBrightness').is_disabled()
        page.locator('#btnApplyVolume').click();page.wait_for_timeout(100)
        assert 'permission denial' in page.locator('#uiNotice').inner_text()
        page.locator('.nav-item[data-page="files"]').click();page.locator('#filesTableWrap [data-action="browseFiles"]').first.click();page.wait_for_timeout(100)
        assert page.locator('#fileDirInput').input_value()==PATH
        page.locator('.nav-item[data-page="remote"]').click();page.wait_for_timeout(100)
        assert 'outdated setting' in page.locator('#remoteStatusBox').inner_text()
        assert page.locator('#newPasswordInput').input_value()==''
        page.locator('#newPasswordInput').fill('long-test-password');page.locator('#confirmPasswordInput').fill('wrong-password');page.get_by_role('button',name='Update Password').click()
        assert 'do not match' in page.locator('#uiNotice').inner_text()
        page.locator('.nav-item[data-page="command"]').click();page.locator('#chatInput').fill('test');page.locator('#btnSendChat').click();page.wait_for_timeout(100)
        assert 'Simulated operation failure' in page.locator('#chatBox').inner_text();assert page.locator('#btnSendChat').is_enabled()
        page.set_viewport_size({'width':360,'height':740});page.wait_for_timeout(100)
        assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')
        page.locator('.mobile-menu-btn').click();page.locator('.nav-item[data-page="remote"]').click();page.wait_for_timeout(100)
        assert page.locator('#page-remote').is_visible()
        assert page.evaluate('document.querySelector(".content").scrollWidth <= document.querySelector(".content").clientWidth + 1')
        page.locator('#newPasswordInput').fill('long-test-password');page.locator('#confirmPasswordInput').fill('long-test-password');page.get_by_role('button',name='Update Password').click();page.wait_for_url('**/login')
        assert 'Password changed' in page.locator('#hint').inner_text()
        page.locator('#pw').fill('wrong');page.locator('#loginBtn').click();page.wait_for_timeout(100)
        assert 'Invalid password' in page.locator('#err').inner_text()
        assert not errors,errors
        assert page.evaluate('window.injected') is None
        print('PASS: 22 navigation pages; escaped hostile data; dynamic app/file arguments; disabled unavailable control; HTTP and operation failures; mobile layout; password mismatch/change/relogin; login failure.')
        browser.close()
if __name__=='__main__': main()
