const $=id=>document.getElementById(id);
const showError=message=>{$('err').textContent=message;};
localStorage.removeItem('patrik_device_token');
const note=sessionStorage.getItem('patrik_login_notice');
if(note){$('hint').style.display='block';$('hint').textContent=note;sessionStorage.removeItem('patrik_login_notice');}
$('showPw').addEventListener('change',()=>{$('pw').type=$('showPw').checked?'text':'password';});
// Preserve the existing first-run local setup flow, without displaying secrets on ordinary logins.
(async()=>{try{const r=await fetch('/api/auth/local-setup-hint',{cache:'no-store'});if(r.ok){const d=await r.json();if(d.has_initial_hint){$('hint').style.display='block';$('hint').textContent=d.hint;}}}catch{}})();
$('pwForm').addEventListener('submit',async e=>{
 e.preventDefault();const btn=$('loginBtn');if(btn.disabled)return;btn.disabled=true;btn.textContent='Signing in…';showError('');
 try{const r=await fetch('/api/auth/login',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({password:$('pw').value}),cache:'no-store'});let d;try{d=await r.json();}catch{throw new Error('Unexpected server response.');}if(!r.ok || !d.ok)throw new Error(typeof d.error==='string'?d.error:typeof d.detail==='string'?d.detail:`Login failed (HTTP ${r.status}).`);$('pw').value='';location.replace('/');}
 catch(e){showError(e.message || 'Cannot connect to PATRIK.');}
 finally{btn.disabled=false;btn.textContent='Sign in to PATRIK';}
});

$('guardianLoginBtn').addEventListener('click',async()=>{const btn=$('guardianLoginBtn');if(btn.disabled||$('loginBtn').disabled)return;if(!$('pw').value){showError('Enter your PATRIK password first.');return;}btn.disabled=true;$('loginBtn').disabled=true;btn.textContent='Verifying…';showError('');try{if(location.hostname!=='localhost')throw new Error('Open http://localhost:8766/login for Windows Hello.');const post=async(path,body)=>{const r=await fetch(path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body),cache:'no-store'});const d=await r.json();if(!r.ok||!d.ok)throw new Error(d.detail||d.error||'Verification failed.');return d;};const d=await post('/api/guardian/login/start',{password:$('pw').value});$('pw').value='';const credential=await guardianNative(d.options,false);await post('/api/guardian/login/finish',{ticket:d.ticket,credential});location.replace('/');}catch(e){showError(e.message);}finally{btn.disabled=false;$('loginBtn').disabled=false;btn.textContent='Password + Windows Hello';}});
